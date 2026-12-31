"""Verified dashboard actions (#1358). Real loopback server and child ccx, disposable hub, fake person and agents."""
import json
import os
import shlex
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import pytest

from ccx import cli, config, grant_actions, grants, ledger, needsyou, pagebuttons, personcheck, queue, settings, ui, ui_grants, workspace
from test_ccx import FAKES
from test_ui import put_run
from test_ui_agent_mode_1356 import agent_words, server  # noqa: F401
from test_ui_board import post as classic_post
from test_ui_runs import HeadlessBrowser, daily_role, request

VERIFY = ["ccx", "verify", "one", "--ok", "1"]
FORGED = {"verified": True, "grant": "other", "argv": ["ccx", "verify", "one", "--ok", "0"]}


def post(srv, path, body):
    """Agent page transport. The classic client sends the same bodies without the preview capability."""
    if path in ("/api/act/prepare", "/api/chat/prepare"):
        path += "?grant_preview=1"
    return classic_post(srv, path, body)


class Check:
    name = "test person"
    answer = "verified"
    available = True

    def __init__(self):
        self.calls = []

    def __call__(self, summary):
        self.calls.append(summary)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer() if callable(self.answer) else self.answer


@pytest.fixture
def page(server, tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    # Seed existing runs as already seen before the live watcher can announce them.
    server.run_seen["one"] = "finished"
    put_run(server.p.hub, "one", root)
    settings.set_setting(server.p, "ui.agent_friendly", "on")
    for name in ("codex", "claude", "gemini"):
        monkeypatch.setenv(f"CCX_{name.upper()}_BIN", str(FAKES / f"fake_{name}.py"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "calls"))
    monkeypatch.setenv("CCX_NO_QUOTA_PROBE", "1")
    monkeypatch.setenv("CCX_NO_BENCH_REFRESH", "1")
    check = Check()
    monkeypatch.setattr(personcheck, "status", lambda: {"available": check.available, "why": "not_built"})
    monkeypatch.setattr(personcheck, "verifier", lambda: check if check.available else None)
    return server, root, check


def rows(srv):
    path = grants.ledger_path(srv.p)
    with grants.ledger_lock(path):
        return grants.read_rows(path)


def preview(srv, argv=VERIFY):
    with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", argv)):
        code, r = post(srv, "/api/act/prepare", FORGED)
    assert code == 200, r
    return r


def confirm(srv, r, kind="act"):
    return post(srv, f"/api/{kind}/run", {"nonce": r["nonce"], **FORGED})


def wait_until(predicate):
    end = time.monotonic() + 40
    while not predicate():
        assert time.monotonic() < end
        time.sleep(.1)


@pytest.mark.parametrize("command", ["verify", "done", "resume", "run"])
def test_preview_verify_and_execute_once(page, command):
    srv, root, check = page
    kind = "chat" if command == "run" else "act"
    assert post(srv, f"/api/{kind}/run", FORGED)[0] == 409
    if command == "run":
        code, r = post(srv, "/api/chat/prepare", {"text": "ccx run --to codex --tier T1 --review off -- inspect alpha"})
        assert code == 200, r
        assert r["target"]["mode"] == "read"
        assert r["expires"] - time.time() > ui.CHAT_TTL_S          # the system dialog needs its share of the time
    elif command == "verify":
        r = preview(srv)
    else:
        queue.add(root, "alpha", "inspect alpha", to="codex", mode="read", minutes=5)
        if command == "done":
            r = preview(srv, ["ccx", "q", "done", "q1", "--ok", "1", "--cwd", str(root)])
        else:
            queue.set_budget(root, 8)
            r = preview(srv, ["ccx", "q", "--cwd", str(root), "resume"])
            assert r["target"]["budget_usd"] == 8 and r["target"]["spent_usd"] == 0
            item = r["target"]["pieces"]["q1"]
            assert (item["title"], item["mode"], item["to"]) == ("alpha", "read", "codex")
    gid, = rows(srv)
    draft = rows(srv)[gid]
    assert not check.calls and draft["state"] == "drafted"
    assert r["summary"] == draft["summary"] and r["fingerprint"] == draft["hash"][:8]
    assert r["expires"] == draft["until_wall"] and "--grant" not in r["cmd"]
    code, out = confirm(srv, r, kind)
    assert code == 200 and out["ok"], out
    assert confirm(srv, r, kind)[0] == 409
    assert check.calls == [r["summary"]]
    if command in ("run", "resume"):
        assert out["started"]
        if command == "run":
            wait_until(lambda: not request(srv, out["result_url"])[1]["pending"])
        else:
            wait_until(lambda: '"results"' in Path(out["log"]).read_text(encoding="utf-8"))
        calls = [json.loads(line) for line in (root.parent / "calls").read_text(encoding="utf-8").splitlines()]
        assert len(calls) == 1 and "inspect alpha" in calls[0]["prompt"]
    elif command == "verify":
        assert ledger.load_run(srv.p, "one")["verdict"]["ok"] is True
    else:
        assert queue.load(root)["items"]["q1"]["verdict"] is True
    assert rows(srv)[gid]["state"] == "done"


@pytest.mark.parametrize("answer,reason", [("cancelled", "cancelled"), (RuntimeError(), "error:RuntimeError"),
                                          (TimeoutError(), "error:TimeoutError"), ("Verified ", "Verified ")])
def test_no_fake_success_and_no_second_prompt(page, answer, reason):
    srv, _, check = page
    check.answer = answer
    with mock.patch.object(ui, "execute") as execute:
        r = preview(srv)
        gid, = rows(srv)
        code, out = confirm(srv, r)
        assert code == 403 and out["error"] == "not_verified"
        row = rows(srv)[gid]
        assert (row["state"], row["why"], row["answer"]) == ("refused", "not_verified", reason)
        assert confirm(srv, preview(srv))[1]["error"] == "verification_cooldown"
        assert len(check.calls) == 1
        execute.assert_not_called()


def test_waiting_does_not_hold_ui_or_allow_another_prompt(page):
    srv, _, check = page
    entered, release = threading.Event(), threading.Event()

    def pause():
        entered.set()
        assert release.wait(15)
        return "verified"

    check.answer = pause
    first, second = preview(srv), preview(srv)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(confirm, srv, first)
        try:
            assert entered.wait(4)
            assert request(srv, "/api/data")[0] == 200
            assert confirm(srv, second)[1]["error"] == "verification_busy"
            assert len(check.calls) == 1
        finally:
            release.set()
        assert running.result()[1]["ok"]
    assert [r["state"] for r in rows(srv).values()].count("done") == 1


def test_changed_target_and_zero_exit_refusal(page):
    srv, root, check = page
    r = preview(srv)
    put_run(srv.p.hub, "one", root, label="changed")
    out = confirm(srv, r)[1]
    assert not out["ok"] and out["reason"] == "changed"
    assert not ledger.load_run(srv.p, "one").get("verdict")
    r = preview(srv)
    with mock.patch.object(ui, "execute", return_value={"ok": True, "exit": 0, "out": '{"delegated":false}'}):
        out = confirm(srv, r)[1]
    assert not out["ok"] and out["reason"] == "not_executed"


def test_background_unconfirmed_and_unknown_are_never_done(page, monkeypatch):
    srv, root, _ = page
    monkeypatch.setattr(ui_grants, "START_WAIT_S", 0)
    argv = ["ccx", "run", "--mode", "read", "--cwd", str(root), "inspect alpha"]
    with mock.patch.object(ui, "execute", return_value={"started": True, "ok": True, "log": "check.log"}):
        out = confirm(srv, preview(srv, argv))[1]
    assert out["started"] and not out["confirmed"] and out["log"] == "check.log"
    gid, = rows(srv)
    with mock.patch.object(ui_grants, "_row", side_effect=grants.Refused("lock")):
        waiting = ui_grants.result(srv.p, gid, {"started": True, "ok": True, "log": "check.log"})
    assert waiting["ok"] and waiting["confirmed"] is False

    def uncertain(p, argv, background):
        gid = argv[argv.index("--grant") + 1]
        path = grants.ledger_path(p)
        with grants.ledger_lock(path):
            grants.append_row(path, {"id": gid, "state": "consuming"})
            grants.append_row(path, {"id": gid, "state": "unknown"})
        return {"exit": 0, "ok": True}

    with mock.patch.object(ui, "execute", uncertain):
        out = confirm(srv, preview(srv))[1]
    assert not out["ok"] and out["reason"] == "outcome_unknown"


@pytest.mark.parametrize("busy", [False, True], ids=["real", "busy-at-confirmation"])
def test_refused_child_does_not_report_background_success(page, monkeypatch, busy):
    srv, root, _ = page
    queue.add(root, "alpha", "inspect alpha", to="codex", mode="read", minutes=5)
    queue.set_budget(root, 8)
    r = preview(srv, ["ccx", "q", "--cwd", str(root), "resume"])
    queue.update(root, "q1", brief="changed")
    gid, = rows(srv)
    children = []
    exited = threading.Event()

    class TrackResume(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            if isinstance(self.args, list) and "--grant" in self.args and gid in self.args:
                children.append(self)

    if busy:
        # Model contention in the parent until it observes the child's exit. Even on a fast machine,
        # the page must report pending and an early rows() call would fail with the original error.
        lock = grants.ledger_lock

        def while_running(path, *args, **kwargs):
            if children and not exited.is_set():
                raise grants.Refused("lock", why="busy")
            return lock(path, *args, **kwargs)

        monkeypatch.setattr(ui_grants, "START_WAIT_S", 0)
        monkeypatch.setattr(grants, "ledger_lock", while_running)

    # The child can hold the ledger lock throughout its target check (#2165).
    # Block on the process handle (waitpid on POSIX) and put the deadline on the event to avoid polling.
    def reap(proc):
        proc.wait()
        exited.set()

    try:
        with mock.patch.object(subprocess, "Popen", TrackResume):
            out = confirm(srv, r)[1]
        child, = children
        assert child.pid == out["pid"]
        threading.Thread(target=reap, args=(child,), daemon=True).start()
        assert exited.wait(40), f"queue resume {child.pid} did not exit"
    finally:
        for proc in children:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    if busy:
        assert out["pending"]
    if out.get("pending"):
        assert out["started"] and out["confirmed"] is False
        assert out.get("grant_state") not in ("done", "refused")
    else:
        assert not out["ok"] and not out["started"] and out["reason"] == "changed"
    log = Path(out["log"])
    assert json.loads(log.read_text(encoding="utf-8"))["delegated"] is False
    final = rows(srv)[gid]
    assert final["state"] in ("refused", "done", "unknown")
    assert (final["state"], final.get("why")) == ("refused", "changed"), final
    assert queue.load(root)["items"]["q1"]["status"] == "todo"
    assert not (root.parent / "calls").exists()


def test_background_preflight_refusal_preserves_approval(page, monkeypatch):
    srv, root, _ = page
    monkeypatch.setattr(ui_grants, "START_WAIT_S", 0)

    def preflight(p, argv, background):
        gid = argv[argv.index("--grant") + 1]
        grants.refusal(p, gid, "run", grants.Refused("mismatch"), dispatch=True)
        return {"started": True, "ok": True, "log": "check.log"}

    with mock.patch.object(ui, "execute", preflight):
        r = preview(srv, ["ccx", "run", "--mode", "read", "--cwd", str(root), "inspect alpha"])
        out = confirm(srv, r)[1]
    assert not out["ok"] and out["reason"] == "changed" and out["grant_state"] == "approved"


def test_role_preview_and_resume_buttons(page):
    srv, root, _ = page
    daily_role(root, '[roles.defaults.build]\nmode="read"\n')
    code, r = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read parser"})
    assert code == 200 and r["effective_defaults"] == r["role"]["effective_defaults"]
    assert r["target"]["mode"] == "read"
    (srv.p.runs / "one" / "brief.md").write_text("Read parser", encoding="utf-8")
    for label, extra in [("b_resume", []), ("b_more_budget", ["--budget", "{usd}"])]:
        with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn(label, ["ccx", "resume", "one", *extra])):
            code, r = post(srv, "/api/act/prepare", {"fill": {"usd": "5"}})
        assert code == 200, r
        assert r["target"]["mode"] == "write" and "Continue the original task." in r["cmd"]
        assert ("--budget" in r["cmd"]) is bool(extra)
        if extra:
            assert "$5" in r["summary"]


def test_only_held_pieces_cannot_be_drafted(page):
    srv, root, _ = page
    queue.add(root, "alpha", "inspect alpha", to="codex", mode="read", minutes=5)
    queue.update(root, "q1", questions=[{"id": "q1.1", "question": "which?"}])
    queue.set_budget(root, 8)
    with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", ["ccx", "q", "--cwd", str(root), "resume"])):
        code, out = post(srv, "/api/act/prepare", {})
    assert code == 403 and "q ls" in out["why"] and out["copy"]
    assert not rows(srv)


def test_unavailable_and_invalid_batch_are_copy_only(page):
    srv, root, check = page
    with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", ["ccx", "q", "--cwd", str(root), "resume"])):
        code, out = post(srv, "/api/act/prepare", {})
        assert code == 403 and "q budget" in out["why"] and out["copy"]
    check.available = False
    with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", VERIFY)):
        code, out = post(srv, "/api/act/prepare", {})
        assert code == 403 and out["copy"] and "nonce" not in out
    assert post(srv, "/api/chat/prepare", {"text": "hello"})[0] == 403
    assert not rows(srv)
    check.available = True
    r = preview(srv)
    check.available = False
    assert confirm(srv, r)[0] == 403
    assert not check.calls and not ledger.load_run(srv.p, "one").get("verdict")


@pytest.mark.parametrize("kind", ["act", "chat"])
def test_ineligible_preview_records_a_refusal_without_command_data(page, kind):
    srv, root, check = page
    route = f"/api/{kind}/prepare"
    if kind == "act":
        argv = ["ccx", "q", "--cwd", str(root), "resume"]
        with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", argv)):
            code, out = post(srv, route, {})
        assert "q budget" in out["why"] and out["copy"]
    else:
        code, out = post(srv, route, {"text": "ccx run -- -"})
        assert out["why"] == "copy_only" and "copy" not in out
    assert code == 403 and "nonce" not in out and not rows(srv) and not check.calls
    event, = [row for row in ledger.rows(srv.p) if row["type"] == "person_check_refused"]
    assert (event["route"], event["kind"], event["why"]) == (route, "spend", out["why"])
    assert not (event.keys() & {"argv", "cmd", "text", "copy", "task"}) and str(root) not in str(event)


def test_off_stays_two_clicks_and_old_nonces_cannot_upgrade(page):
    srv, _, check = page
    settings.set_setting(srv.p, "ui.agent_friendly", "off")
    r = preview(srv)
    assert "summary" not in r and not rows(srv)
    assert confirm(srv, r)[1]["ok"]
    old = preview(srv)
    settings.set_setting(srv.p, "ui.agent_friendly", "on")
    code, reply = confirm(srv, old)
    assert code == 403 and reply["error"] == "person_check_unavailable" and "copy" not in reply
    assert confirm(srv, old)[0] == 409
    assert not check.calls and not rows(srv)


@pytest.mark.parametrize("available", [False, True])
def test_queue_preview_made_before_protection_needs_a_new_snapshot(page, available):
    srv, root, check = page
    settings.set_setting(srv.p, "ui.agent_friendly", "off")
    queue.set_budget(root, 8)
    queue.add(root, "alpha", "inspect alpha", to="codex", mode="read")
    old = preview(srv, ["ccx", "q", "--cwd", str(root), "resume"])
    queue.add(root, "beta", "inspect beta", to="codex", mode="write")
    settings.set_setting(srv.p, "ui.agent_friendly", "on")
    check.available = available
    with mock.patch.object(ui, "execute") as execute:
        code, reply = confirm(srv, old)
        assert code == 409 and "preview again" in reply["error"] and "copy" not in reply
        assert confirm(srv, old)[0] == 409
        execute.assert_not_called()
    assert not check.calls and not srv.pending and not rows(srv)


@pytest.mark.parametrize("route", ["act", "chat"])
@pytest.mark.parametrize("err", [OSError, ValueError, LookupError])
def test_unwritten_preview_never_offers_a_command_or_internal_error(page, route, err):
    srv, _, check = page
    with mock.patch.object(grants, "append_row", side_effect=err("private details")), \
            mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", VERIFY)):
        code, out = post(srv, f"/api/{route}/prepare", {"text": "inspect alpha"})
    assert code == 409 and "preview again" in out["error"], out
    assert "copy" not in out and "private details" not in str(out)
    assert not check.calls and not srv.pending and not srv.chats and not rows(srv)


def copied_argv(command):
    """Parse the copy without executing it. On Windows also check its native argument boundaries."""
    words = shlex.split(command)
    if os.name == "nt":
        import ctypes
        split = ctypes.WinDLL("shell32").CommandLineToArgvW
        split.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
        split.restype = ctypes.POINTER(ctypes.c_wchar_p)
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        count = ctypes.c_int()
        args = split(command, ctypes.byref(count))
        assert args
        try:
            assert args[:count.value] == words
        finally:
            free(args)
    return words


@pytest.mark.parametrize("send,available", [(classic_post, False), (post, False), (post, True)],
                         ids=["classic", "unavailable", "available"])
def test_chat_copy_uses_checked_options_and_the_selected_project(page, send, available):
    from ccx import cli
    srv, root, check = page
    check.available = available
    other = root.parent / "other project"
    other.mkdir()
    srv.run_seen["two"] = "finished"
    put_run(srv.p.hub, "two", other)

    def copied(text):
        code, out = send(srv, "/api/chat/prepare", {"project": ui.project_key(other), "text": text})
        assert code == 403 and out["error"] == "person_check_unavailable"
        assert "nonce" not in out and "argv" not in out
        command = out.get("copy")
        assert command and command != text, out
        argv = copied_argv(command)
        assert argv[0] == "ccx" and "--grant" not in argv and "--confirmed" not in argv
        assert argv[-2] == "--"
        parsed = cli.parse(argv[1:])
        assert Path(parsed.cwd) == other.resolve()
        return parsed

    with mock.patch.object(ui, "execute_chat") as execute:
        discussion = copied('ccx discuss --with codex,claude --rounds 2 --tier T1 -- "which option & why?"')
        assert discussion.cmd == "discuss" and not discussion.confirmed
        assert (discussion.with_, discussion.rounds, discussion.tier) == ("codex,claude", 2, "T1")
        assert discussion.question == ["which option & why?"]
        say = copied('ccx say --to codex --thread "phase one" -- "literal; & text"')
        assert (say.cmd, say.to, say.thread, say.message) == ("say", "codex", "phase one", ["literal; & text"])
        assert copied("ccx say hello").to == "all"
        execute.assert_not_called()
    assert not srv.chats and not rows(srv) and not check.calls
    srv.observe_runs()  # include the same lifecycle scan a slower request can encounter
    assert not ui.board.entries(root) and not ui.board.entries(other)


@pytest.mark.parametrize("available", [True, False])
def test_chat_copy_never_echoes_invalid_commands_or_prepares_reviews(page, available):
    srv, root, check = page
    check.available = available
    for text in ("ccx review one", "ccx run -- -", "ccx undo one", "ccx discuss --confirmed now",
                 "ccx discuss --rounds 4 why", "ccx discuss --with codex,codex why",
                 "ccx discuss --with unknown,codex why",
                 "ccx say --cwd other hi", "ccx say --to nobody hi", "ccx say --to codex --to claude hi",
                 "ccx say --now hi", "ccx say --thread alpha", 'ccx say -- ""', "ccx say -- -"):
        code, out = post(srv, "/api/chat/prepare", {"text": text})
        assert code == 403 and "copy" not in out and "nonce" not in out, (text, out)
    assert not list((srv.p.runs / "one").glob("ui-review-*.md"))
    assert not srv.chats and not rows(srv) and not check.calls and not ui.board.entries(root)


@pytest.mark.parametrize("available", [True, False])
def test_chat_mode_switch_only_offers_unconfirmed_manual_commands(page, available):
    srv, root, check = page
    check.available = available
    settings.set_setting(srv.p, "ui.agent_friendly", "off")
    discussion = post(srv, "/api/chat/prepare", {"text": "ccx discuss what next"})[1]
    message = post(srv, "/api/chat/prepare", {"text": "ccx say --to codex hello"})[1]
    settings.set_setting(srv.p, "ui.agent_friendly", "on")
    with mock.patch.object(ui, "execute_chat") as execute:
        for draft in (discussion, message):
            code, out = confirm(srv, draft, "chat")
            assert code == 403 and "copy" in out
            argv = copied_argv(out["copy"])
            assert "--confirmed" not in argv and "--grant" not in argv
            assert Path(argv[argv.index("--cwd") + 1]) == root.resolve()
            assert draft["nonce"] not in srv.chats
        execute.assert_not_called()
    assert not rows(srv) and not check.calls and not ui.board.entries(root)


@pytest.mark.parametrize("available", [True, False])
def test_manual_chat_keeps_the_original_operation_after_a_mode_switch(page, available):
    srv, root, check = page
    settings.set_setting(srv.p, "ui.agent_friendly", "off")
    texts = ("ccx review one", "ccx show one", "ccx run -- -", "ccx run -- --brief-file")
    review, show, stdin, run = [post(srv, "/api/chat/prepare", {"text": text})[1] for text in texts]
    assert review["argv"][-2] == "--brief-file" and Path(review["argv"][-1]).is_file()
    settings.set_setting(srv.p, "ui.agent_friendly", "on")
    check.available = available
    with mock.patch.object(ui, "execute_chat") as execute:
        for r in (review, show, stdin):
            code, out = confirm(srv, r, "chat")
            assert code == 403 and "copy" not in out and "nonce" not in out, out
        code, out = confirm(srv, run, "chat")
        assert code == 403 and copied_argv(out["copy"]) == run["argv"]  # literal task, not a file option
        check.available = True
        for r in (review, show, stdin, run):
            assert confirm(srv, r, "chat")[0] == 409
        execute.assert_not_called()
    assert not rows(srv) and not check.calls and not ui.board.entries(root)


@pytest.mark.parametrize("change", ["removed", "template", "unreadable", "startup"])
def test_manual_chat_requires_a_current_role(page, change, monkeypatch):
    srv, root, check = page
    path = daily_role(root)
    if change == "template":
        settings.set_setting(srv.p, "ui.agent_friendly", "off")
        template = root / ".ccx" / "briefs" / "templates" / "build.md"
        template.parent.mkdir(parents=True)
        template.write_text("First: {task}", encoding="utf-8")
    r = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read parser"})[1]
    before = rows(srv)
    if change == "template":
        template.write_text("Second: {task}", encoding="utf-8")
        settings.set_setting(srv.p, "ui.agent_friendly", "on")
    elif change == "startup":
        def fail():
            daily_role(root, '[roles.defaults.build]\nmode="write"\n')
            raise RuntimeError("provider unavailable")

        monkeypatch.setattr(personcheck, "verifier", fail)
    else:
        check.available = False
        if change == "removed":
            path.write_text("[roles]\n", encoding="utf-8")
        else:
            monkeypatch.setattr(srv, "role_preview", mock.Mock(side_effect=RuntimeError()))
    with mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, r, "chat")
        assert code == 409 and "preview again" in out["error"] and "copy" not in out, out
        check.available = True
        assert confirm(srv, r, "chat")[0] == 409
        execute.assert_not_called()
    assert rows(srv) == before and not check.calls and not ui.board.entries(root)


def test_manual_chat_rechecks_a_role_when_drafting_fails(page):
    srv, root, check = page
    daily_role(root)

    def fail(*args, **kwargs):
        daily_role(root, '[roles.defaults.build]\nmode="write"\n')
        raise ValueError("draft unavailable")

    with mock.patch.object(ui_grants, "draft", side_effect=fail):
        code, out = post(srv, "/api/chat/prepare", {"text": "ccx run --role build -- Read parser"})
    assert code == 409 and "preview again" in out["error"] and "copy" not in out, out
    assert not srv.chats and not rows(srv) and not check.calls and not ui.board.entries(root)


@pytest.mark.parametrize("available", [True, False])
def test_manual_chat_preserves_the_role_and_arguments_or_omits_the_copy(page, available):
    srv, root, check = page
    daily_role(root)
    good = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read 路径 A & B\\"})[1]
    inexact = post(srv, "/api/chat/prepare", {"text": "Inspect $HOME"})[1]
    check.available = available
    with mock.patch.object(personcheck, "verifier", return_value=None), mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, good, "chat")
        assert code == 403 and copied_argv(out["copy"]) == good["argv"]
        code, out = confirm(srv, inexact, "chat")
        assert code == 403 and "copy" not in out, out
        execute.assert_not_called()
    assert not srv.chats and not check.calls and not ui.board.entries(root)


@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize("change", ["redirect", "new_folder"])
def test_chat_copy_requires_the_same_directory_as_the_preview(page, available, change):
    srv, root, check = page
    check.available = available
    settings.set_setting(srv.p, "ui.agent_friendly", "off")
    drafts = [post(srv, "/api/chat/prepare", {"text": text})[1] for text in
              ("inspect alpha", "ccx discuss what next", "ccx say --to codex hello")]
    settings.set_setting(srv.p, "ui.agent_friendly", "on")
    root.rename(root.with_name("original"))
    if change == "redirect":
        other = root.with_name("other")
        other.mkdir()
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(other), str(root))
        else:
            root.symlink_to(other, target_is_directory=True)
        assert root.resolve(strict=True) == other.resolve(strict=True)
    else:
        root.mkdir()
    with mock.patch.object(ui, "execute_chat") as execute, mock.patch.object(ui.board, "post") as send:
        for draft in drafts:
            code, out = confirm(srv, draft, "chat")
            assert code in (403, 409) and "copy" not in out
            assert draft["nonce"] not in srv.chats
        execute.assert_not_called()
        send.assert_not_called()
    assert not check.calls and not rows(srv)


@pytest.mark.parametrize("loss", ["project", "expiry"])
def test_manual_chat_requires_a_live_preview_and_project(page, loss):
    srv, root, check = page
    r = post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
    if loss == "project":
        root.rename(root.with_name("moved"))
        check.available = False
        code, out = confirm(srv, r, "chat")
    else:
        with mock.patch.object(ui, "time", wraps=ui.time) as clock:
            def late_failure():
                clock.time.return_value = r["expires"] + 1
                raise RuntimeError("provider unavailable")

            with mock.patch.object(personcheck, "verifier", side_effect=late_failure):
                code, out = confirm(srv, r, "chat")
    assert code == 403 and "copy" not in out, out
    assert not check.calls and not srv.chats


def test_unsupported_routes_stay_copy_only(page):
    srv, _, check = page
    for path, body in [("chat/prepare", {"text": "ccx discuss what next"}),
                       ("chat/prepare", {"text": "ccx say hi"}), ("say/prepare", {"text": "hi"}),
                       ("say/run", FORGED), ("suggestion", {"id": 1, "accept": True})]:
        assert post(srv, "/api/" + path, body)[0] == 403
    desk = ui.UI(srv.p, workbench=True)
    thread = threading.Thread(target=desk.serve, daemon=True)
    thread.start()
    try:
        for action in ("accept", "return", "reply"):
            for step in ("prepare", "confirm"):
                assert post(desk, "/api/workbench/" + step, {"action": action})[0] == 403
    finally:
        desk.stop()
        thread.join(5)
    assert not check.calls and not rows(srv)


def test_classic_page_copies_without_drafting(page):
    srv, _, check = page
    with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", VERIFY)):
        for route, body, expected in (("act", FORGED, "ccx verify one"),
                                      ("chat", {"text": "inspect alpha"}, "ccx run")):
            code, out = classic_post(srv, f"/api/{route}/prepare", body)
            assert code == 403 and out["error"] == "person_check_unavailable"
            assert expected in out["copy"] and "nonce" not in out
    assert not rows(srv) and not check.calls


@pytest.mark.parametrize("kind", ["act", "chat"])
def test_exception_after_verification_is_unknown(page, kind):
    srv, _, check = page
    r = preview(srv) if kind == "act" else post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
    with mock.patch.object(ui, "execute_chat" if kind == "chat" else "execute", side_effect=OSError("log full")):
        code, out = confirm(srv, r, kind)
    assert len(check.calls) == 1 and not out["ok"] and out["reason"] == "outcome_unknown"


def test_lost_verifier_keeps_manual_fallback_and_records_refusal(page):
    srv, _, check = page
    r = preview(srv)
    with mock.patch.object(personcheck, "verifier", return_value=None):
        code, out = confirm(srv, r)
    assert code == 403 and out["error"] == "person_check_unavailable"
    assert out.get("copy", "").startswith("ccx verify one")
    assert any(row.get("type") == "person_check_refused" and row.get("route") == "/api/act/run"
               for row in ledger.rows(srv.p))
    assert not check.calls and not ledger.load_run(srv.p, "one").get("verdict")


def test_expired_preview_and_pre_prompt_errors_do_not_cool_down(page):
    srv, _, check = page
    r = preview(srv)
    srv.pending[r["nonce"]]["until"] = time.time() - 1
    assert confirm(srv, r)[0] == 409
    for code in ("expired", "lock"):
        r = preview(srv)
        with mock.patch.object(grants.Guard, "approve", side_effect=grants.Refused(code)):
            assert confirm(srv, r)[1]["error"] == code
    with mock.patch.object(personcheck, "verifier", return_value=None):
        assert confirm(srv, preview(srv))[0] == 403
    assert not check.calls
    assert confirm(srv, preview(srv))[1]["ok"] and len(check.calls) == 1


def test_slow_chat_still_posts_and_probes_once_per_request(page, monkeypatch):
    srv, root, _ = page
    monkeypatch.setattr(ui_grants, "START_WAIT_S", 0)
    with mock.patch.object(personcheck, "status", wraps=personcheck.status) as status:
        r = post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
        assert status.call_count == 1
        with mock.patch.object(ui, "execute_chat", return_value={"started": True, "ok": True, "log": "out.log"}):
            out = confirm(srv, r, "chat")[1]
        assert status.call_count == 2 and out["confirmed"] is False
        assert any("inspect alpha" in e["text"] for e in ui.board.entries(root))
        assert post(srv, "/api/chat/prepare", {"text": "ccx discuss hi"})[0] == 403
        assert status.call_count == 3


@pytest.mark.parametrize("out,receipt,expected", [
    ({"exit": 7, "ok": False, "out": "failure"}, {"exit": 0}, 7),
    ({"exit": None, "ok": False}, {}, None),
    ({"started": True, "ok": True}, {"exit": 3}, 3),
])
def test_done_with_command_error_is_still_executed(page, out, receipt, expected):
    srv, _, _ = page
    with mock.patch.object(ui_grants, "_row", return_value={"state": "done", "receipt": receipt}):
        answer = ui_grants.result(srv.p, "gid", out)
    assert answer["ok"] and answer["grant_state"] == "done" and answer["command_exit"] == expected


def test_ready_count_only_in_preview(page):
    srv, root, _ = page
    queue.set_budget(root, 10)
    queue.add(root, "alpha", "inspect alpha", mode="read", to="codex")
    queue.add(root, "beta", "check beta", mode="write", to="codex", deps=["q1"])
    r = preview(srv, ["ccx", "q", "--cwd", str(root), "resume"])
    assert r["ready_count"] == 1 and "1 ready" in r["summary"]
    gid, = rows(srv)
    assert "ready_count" not in rows(srv)[gid]["target"]
    with mock.patch.object(queue, "ready", side_effect=AssertionError("do not recalculate at admission")):
        from ccx import grant_dispatch
        assert grant_dispatch.target(srv.p, rows(srv)[gid]["op"], live=True) == r["target"]


def test_dialog_distinguishes_separators_and_literal_escapes():
    op = {"project": "app", "executor": "q accept", "payload": {"ids": ["q1"]}}

    def summary(check):
        parts = {"pieces": {"q1": {"title": "test", "check": check}}}
        return grants._dialog(grant_actions._describe(op, parts), "01234567")

    names = ["a·b.py", "a•b.py", r"a\u00b7b.py", "a\nb.py", r"a\nb.py", "a b.py"]
    seen = {summary("python " + name) for name in names}
    assert len(seen) == len(names)
    assert all(s.endswith("#01234567") and "\n" not in s for s in seen)
    assert "a · b" not in summary("python a · b")
    long = summary("·" * 160)
    assert "option omitted" in long and len(long.encode("utf-16-le")) <= 1024


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_browser_inherited_check_and_title_keep_distinct_text(page, tmp_path):
    from test_queue_accept import AcceptEnv
    srv, root, check = page
    env = AcceptEnv()
    env.work, env.hub = root, srv.p.hub
    env.repo()
    item = env.piece("alpha · title", {"alpha.txt": "alpha"})
    queue.update(root, item, check={"file_exists": "a·b.py"}, check_from=None)
    other = env.piece("beta • title", {"beta.txt": "beta"})
    queue.update(root, other, check={"file_exists": "a•b.py"}, check_from=None)
    cmd = ["ccx", "q", "accept", item, other, "--cwd", str(root)]
    r = preview(srv, cmd)
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "checks")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#decisions button') && !refresh.disabled")
        browser.evaluate("window.responseForPreview = " + json.dumps(r))
        browser.evaluate("""const send = window.fetch;
          window.fetch = (url, opts) => url.includes('/act/prepare')
            ? Promise.resolve(new Response(JSON.stringify(responseForPreview))) : send(url, opts);
          document.querySelector('#decisions button').click(); true""")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        items = browser.evaluate("[...preview.querySelectorAll('li')].map(l => l.innerText)")
        assert len(items) == 2
        assert "alpha · title" in items[0] and "a·b.py exists" in items[0]
        assert "beta • title" in items[1] and "a•b.py exists" in items[1]
        assert not check.calls
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_browser_undo_shows_a_newline_in_one_name_as_one_entry(undo_page, tmp_path, monkeypatch):
    srv, check, plan = undo_page
    plan.update(restore=["a\nb", "a", "b", r"a\nb"])
    changed = [{"path": name} for name in [*plan["restore"], "new"]]
    monkeypatch.setattr(ui, "judge", lambda *_: {"changed": changed})
    assert ui.undo_preview(srv.p, "one", full=True)["restore"] == plan["restore"]
    settings.set_setting(srv.p, "ui.lang", "en")
    table = agent_words()["en"]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "one-name")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        label = json.dumps(table["b_undo"])
        undo = f"[...tasks.querySelectorAll('button')].find(b => b.textContent.includes({label}))"
        browser.wait_for(f"!!{undo} && !refresh.disabled")
        browser.evaluate(f"{undo}.click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        groups = browser.evaluate("[...preview.querySelectorAll('p')].map(p => p.innerText)")
        files, = [group for group in groups if group.startswith(table["undo_restore"] + "\n")]
        names = files.split("\n")[1:]
        assert len(names) == len(set(names)) == 4 and names[1:3] == ["a", "b"]
        assert not check.calls
    finally:
        browser.close()


@pytest.mark.parametrize("odd", ["\u3164", "\u2800", "\u05d0", "\u22c5", "\uff02", "\u200b"])
def test_an_odd_letter_of_a_title_is_written_out_in_the_window(odd):
    op = {"project": "app", "executor": "q accept", "payload": {"ids": ["q1"]}}
    text = grant_actions._describe(op, {"pieces": {"q1": {"title": f"整理，好 {odd} x", "check": "y"}}})
    assert odd not in text and f"整理，好 \\u{ord(odd):04x} x" in text


def test_a_long_branch_name_does_not_push_out_that_the_branch_is_protected():
    op = {"project": "p" * 90, "executor": "q accept", "payload": {"ids": ["q1"], "into_protected": True}}
    for branch in ("\u0436" * 200, "b" * 240):
        text = grants._dialog(grant_actions._describe(op, {"branch": branch, "tip": "abcdef0123", "pieces": {}}), "01234567")
        assert "protected branch allowed" in text and "abcdef01" in text and text.endswith("#01234567")


def test_dialog_options_separators_and_omissions(page):
    srv, root, _ = page
    r = preview(srv, ["ccx", "run", "--cwd", str(root), "--tier", "T1", "--model", "large",
                      "--effort", "high", "--review", "off", "--budget", "6", "--", "inspect · trap"])
    text = r["summary"]
    for flag in ("--tier T1", "--model large", "--effort high", "--review off", "sub-agents", "$6"):
        assert text.index(flag) < text.index("inspect"), text
    assert "inspect · trap" not in text
    op = {"executor": "q resume", "project": "a · b", "payload": {"future_option": "x" * 700}}
    target = {"pieces": {f"q{i}": {"mode": "write" if i >= 57 else "read", "title": f"p{i} · trick"}
                         for i in range(60)}}
    summary = grants._dialog(grant_actions._describe(op, target), "abcdef0123")
    assert "1 option" in summary and "page" in summary and "3 can write" in summary
    assert "a · b" not in summary and " · trick" not in summary and len(summary) <= 512


@pytest.mark.parametrize("cmd,args,expected", [
    ("verify", dict(run_id="one", ok=False, reason="wrong", note="bad · note"), ["wrong", "bad", "note"]),
    ("q done", dict(ids=["q1"], ok=True, notes=["read it"]), ["read it"]),
    ("q accept", dict(ids=["q1"], check="pytest abc"), ["pytest abc"]),
])
def test_dialog_includes_record_and_check(cmd, args, expected):
    op = {"executor": cmd, "project": "p", "payload": args}
    target = {"pieces": {"q1": {"title": "My title"}}} if cmd.startswith("q ") else {}
    text = grant_actions._describe(op, target)
    assert all(word in text.split("My title")[0] for word in expected) and "bad · note" not in text


@pytest.mark.parametrize("cmd", ["resume", "undo", "accept"])
def test_other_real_children(page, cmd):
    from test_grants_actions_1358 import GrantEnv
    srv, root, check = page
    # Use the same disposable repo, worktree and write-run helpers as the CLI grant tests.
    env = GrantEnv()
    env.work, env.hub, env.p, env.env = root, srv.p.hub, srv.p, dict(os.environ)
    env.repo()
    if cmd == "resume":
        rid = env.written_run()
        with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b_resume", ["ccx", "resume", rid])):
            code, r = post(srv, "/api/act/prepare", {})
        assert code == 200 and "Continue the original task." in r["cmd"]
    else:
        r = preview(srv, ["ccx", *env.argv(cmd)])
    gid, = rows(srv)
    code, out = confirm(srv, r)
    assert code == 200 and out["ok"], out
    if cmd != "undo":
        log = Path(out["log"])
        marker = '"accepted"' if cmd == "accept" else '"run_id"'
        wait_until(lambda: marker in log.read_text(encoding="utf-8"))
    assert len(check.calls) == 1 and rows(srv)[gid]["state"] == "done"
    if cmd == "undo":
        assert (root / "shared.txt").read_text(encoding="utf-8").strip() == "base"
    elif cmd == "accept":
        assert (root / "accept.txt").is_file()
    else:
        assert "Continue the original task." in (root.parent / "calls").read_text(encoding="utf-8")


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_browser_receipts_and_unavailable_reason(page, tmp_path, lang):
    srv, _, _ = page
    settings.set_setting(srv.p, "ui.lang", lang)
    table = agent_words()[lang]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "receipts")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#decisions button') && !refresh.disabled")
        browser.evaluate("""window.realFetch = fetch;
          window.fetch = (url, opts) => {
            if (!url.endsWith('/act/run')) return realFetch(url, opts);
            if (reply === 'drop') return Promise.reject(Error('disconnected'));
            return Promise.resolve(new Response(reply === 'broken' ? '{' : JSON.stringify(reply),
                {status: reply.error ? 403 : 200}));
          }; true""")

        def receipt(reply):
            browser.evaluate("window.reply = " + json.dumps(reply))
            browser.evaluate("document.querySelector('#decisions button').click()")
            browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
            browser.evaluate("preview.querySelector('button').click()")
            browser.wait_for("!refresh.disabled && !preview.querySelector('button')")
            return browser.evaluate("document.querySelector('#receipt').textContent")

        for reply in ("drop", "broken", {}, {"ok": False, "reason": "outcome_unknown"}):
            assert receipt(reply) == table["af_outcome_unknown"]
        assert receipt({"ok": True, "started": True, "confirmed": False, "log": "run.log"}) == (
            table["af_pending"].replace("{where}", "run.log"))
        assert receipt({"ok": True, "started": True, "confirmed": False, "run_id": "one",
                        "grant_state": "consuming"}) == table["af_pending"].replace("{where}", "ccx show one")
        denied = receipt({"ok": False, "grant_state": "refused", "reason": "changed"})
        assert table["af_changed"] in denied and table["af_refused"] in denied
        assert not browser.evaluate("preview.querySelector('pre') !== null")
        warning = receipt({"ok": True, "grant_state": "done", "command_exit": 9, "started": True})
        assert table["af_executed_exit"].replace("{exit}", "9") in warning
        left = receipt({"ok": True, "grant_state": "done", "exit": 0, "left": "the queue is busy <b>. ccx q run"})
        assert table["af_left"] in left and "busy <b>. ccx q run" in left
        why = "hello:unexpected"
        msg = receipt({"error": "person_check_unavailable", "why": why})
        assert msg.startswith(table["af_not_you"]) and why in msg
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("left", ["", "the queue is busy <b>. ccx q run"])
def test_browser_dashboard_shows_what_is_left(page, tmp_path, left):
    """#1629: "Done" alone would hide what the command says is still to do."""
    srv, _, _ = page
    settings.set_setting(srv.p, "ui.agent_friendly", "off")
    project, = ui.collect(srv.p)["projects"]
    where = f"&/{project['id']}/{project['tasks'][0]['id']}"
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "left")
    out = {"exit": 0, "ok": True, "out": "", **({"left": left} if left else {})}
    try:
        browser.call("Page.addScriptToEvaluateOnNewDocument", {"source": "localStorage.setItem('ccx-lang', 'en')"})
        browser.call("Page.navigate", {"url": srv.url + where})
        browser.wait_for("!!document.querySelector('[data-sel=one]')")
        browser.evaluate("document.querySelector('[data-sel=one]').dispatchEvent(new MouseEvent('click', {bubbles: true}))")
        browser.wait_for("!!document.querySelector('[data-btn=a0]')")
        with mock.patch.object(ui, "execute", return_value=out):
            browser.evaluate("document.querySelector('[data-btn=a0]').click()")
            browser.wait_for("!!document.querySelector('[data-do=act-run]')")
            browser.evaluate("document.querySelector('[data-do=act-run]').click()")
            browser.wait_for("!!document.querySelector('.banner.ok')")
        said = browser.evaluate("document.querySelector('.banner.ok').textContent")
        assert "Done: ccx verify one --ok 1" in said
        assert (left in said) if left else ("Still to do" not in said)
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("reply", [
    {"ok": True, "error": ""},
    {"ok": True, "started": True, "confirmed": False, "log": "  "},
    {"ok": True, "started": True, "confirmed": False, "run_id": {}},
    {"ok": True, "started": True, "confirmed": False, "run_id": " ", "log": "run.log"},
    {"ok": True, "started": True, "confirmed": False, "grant_state": "done"},
    {"ok": True, "started": True, "confirmed": False, "grant_state": "refused", "log": "run.log"},
])
def test_browser_requires_a_complete_success_receipt(page, tmp_path, lang, reply):
    srv, _, check = page
    settings.set_setting(srv.p, "ui.lang", lang)
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "incomplete")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#decisions button') && !refresh.disabled")
        browser.evaluate("window.reply = " + json.dumps(reply))
        browser.evaluate("""const send = window.fetch;
          window.fetch = (url, opts) => url.endsWith('/act/run')
            ? Promise.resolve(new Response(JSON.stringify(reply)))
            : send(url, opts);
          document.querySelector('#decisions button').click()""")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        assert browser.evaluate("!!preview.querySelector('pre')")
        browser.evaluate("preview.querySelector('button').click()")
        browser.wait_for("!refresh.disabled")
        assert browser.evaluate("receipt.textContent") == agent_words()[lang]["af_outcome_unknown"]
        assert not browser.evaluate("!!preview.querySelector('pre, button')")
        assert not check.calls
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["en", "zh"])
def test_expired_action_drops_the_copy_across_a_mode_change(page, tmp_path, lang):
    srv, _, check = page
    settings.set_setting(srv.p, "ui.lang", lang)
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "expired-action")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#decisions button') && !refresh.disabled")
        settings.set_setting(srv.p, "ui.agent_friendly", "off")
        browser.evaluate("document.querySelector('#decisions button').click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        assert browser.evaluate("!!preview.querySelector('pre')")
        with srv.lock:
            job, = srv.pending.values()
            assert job["gid"] is None
            job["until"] = 0
        settings.set_setting(srv.p, "ui.agent_friendly", "on")
        with mock.patch.object(ui, "execute") as execute:
            browser.evaluate("preview.querySelector('button').click()")
            browser.wait_for("!refresh.disabled")
            assert agent_words()[lang]["af_err_expired"] in browser.evaluate("receipt.textContent")
            assert not browser.evaluate("!!preview.querySelector('pre, button')")
            execute.assert_not_called()
        assert not check.calls
    finally:
        browser.close()


def test_button_passes_the_full_preview_hash_to_the_prompt(page):
    srv, _, check = page
    draft = preview(srv)
    gid, = rows(srv)
    expected = rows(srv)[gid]["hash"]
    assert draft["fingerprint"] == expected[:8]
    with mock.patch.object(srv.prompts, "approve", side_effect=grants.Refused("changed")) as approve:
        with mock.patch.object(ui, "execute") as execute:
            assert confirm(srv, draft)[0] == 403
            execute.assert_not_called()
    assert not check.calls
    approve.assert_called_once_with(srv.p, gid, expected_hash=expected)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_expired_ordinary_chat_preview_is_removed_too(page, tmp_path):
    srv, _, check = page
    settings.set_setting(srv.p, "ui.lang", "en")
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "ordinary")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#compose button') && !refresh.disabled")
        settings.set_setting(srv.p, "ui.agent_friendly", "off")
        browser.evaluate("""document.querySelector('#draft').value = 'inspect alpha';
          document.querySelector('#compose button').click()""")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        with srv.lock:
            job, = srv.chats.values()
            assert job["gid"] is None
            job["until"] = 0
        with mock.patch.object(ui, "execute_chat") as execute:
            browser.evaluate("preview.querySelector('button').click()")
            browser.wait_for("!refresh.disabled")
            assert agent_words()["en"]["af_err_expired"] in browser.evaluate("receipt.textContent")
            assert not browser.evaluate("!!preview.querySelector('pre, button')")
            execute.assert_not_called()
        assert not check.calls
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_browser_distinguishes_ledger_error_from_cancelled_check(page, tmp_path, lang):
    srv, _, check = page
    settings.set_setting(srv.p, "ui.lang", lang)
    table = agent_words()[lang]
    check.answer = "cancelled"
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "errors")

    def prepare():
        browser.evaluate("document.querySelector('#decisions button').click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")

    def submit():
        browser.evaluate("preview.querySelector('button').click()")
        browser.wait_for("!refresh.disabled && !preview.querySelector('button')")
        return browser.evaluate("receipt.textContent")

    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#decisions button') && !refresh.disabled")
        prepare()
        with mock.patch.object(grants, "append_row", side_effect=OSError()):
            error = submit()
        assert not check.calls
        prepare()
        cancelled = submit()
        assert len(check.calls) == 1 and table["af_not_verified"] in cancelled
        assert error != cancelled and "10" not in error
        assert table["af_verification_error"] in error
    finally:
        browser.close()


def test_the_answer_says_that_the_person_pressed_cancel(page):
    srv, _, check = page
    for answer, more in ("hello:Canceled", {"canceled": True}), ("hello:RetriesExhausted", {}):
        check.answer = answer
        srv.prompts.retry_at = 0
        assert confirm(srv, preview(srv)) == (403, {"error": "not_verified", **more})


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_browser_says_only_that_the_person_pressed_cancel(page, tmp_path, lang):
    srv, _, check = page
    settings.set_setting(srv.p, "ui.lang", lang)
    check.answer, table = "hello:Canceled", agent_words()[lang]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "canceled")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#decisions button') && !refresh.disabled")
        browser.evaluate("document.querySelector('#decisions button').click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        browser.evaluate("preview.querySelector('button').click()")
        browser.wait_for("!refresh.disabled && !preview.querySelector('button')")
        said = browser.evaluate("receipt.textContent")
        assert table["af_canceled"] in said and table["af_not_verified"] not in said
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_browser_classic_runs_page_only_copies(page, tmp_path):
    srv, _, check = page
    project = request(srv, "/api/data")[1]["projects"][0]
    task = project["tasks"][0]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "classic")
    try:
        browser.call("Page.navigate", {"url": srv.url.replace("/#", "/runs#")})
        browser.wait_for("location.hash === '#/runs' && !!document.querySelector('.run-table')")
        browser.evaluate("location.hash = '#/'")
        browser.wait_for("!!document.querySelector('#chat-input')")
        browser.evaluate("""const field = document.querySelector('#chat-input');
          field.value = 'inspect alpha'; field.dispatchEvent(new Event('input', {bubbles:true}));
          document.querySelector('[data-chat=preview]').click()""")
        browser.wait_for("!!document.querySelector('.ui-chat [role=status]')")
        assert "ccx run" in browser.evaluate("document.querySelector('.ui-chat [role=status]').innerText")
        assert not browser.evaluate("!!document.querySelector('[data-chat=confirm]')")
        browser.evaluate("location.hash = " + json.dumps(f"#/{project['id']}/{task['id']}"))
        browser.wait_for("!!document.querySelector('[data-btn=a0]')")
        browser.evaluate("document.querySelector('[data-btn=a0]').click()")
        browser.wait_for("document.querySelector('[data-actbox]').innerText.includes('ccx verify one')")
        assert not browser.evaluate("!!document.querySelector('[data-do=act-run]')")
        assert not rows(srv) and not check.calls
    finally:
        browser.close()


@pytest.mark.parametrize("unit", ["·", "\u200b", "\U000e0001"])
def test_escaped_project_leaves_room_for_the_queue_budget(unit):
    project = "start-" + unit * 90 + "-end"
    op = {"executor": "q resume", "project": project, "payload": {}}
    target = {"pieces": {f"q{i}": {"mode": "write", "title": "task" + str(i)} for i in range(60)},
              "budget_usd": 25, "spent_usd": 4}
    desc = grant_actions._describe(op, target, ready_count=60, interrupted_count=2)
    text = grants._dialog(desc, "01234567")
    assert len(text.encode("utf-16-le")) <= 1024 and text.endswith("#01234567")
    for field in ("start-", "-end", "characters omitted", "60 pieces", "60 ready",
                  "2 interrupted", "limit $25, spent $4", "pieces omitted"):
        assert field in text


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("ending", ["\u200b", r"\u200b", "\U000e0001", r"\udb40\udc01"])
def test_browser_long_chat_preview_shows_escaped_argument_without_changing_the_task(page, tmp_path, ending):
    srv, _, check = page
    brief = "inspect " + "x" * 650 + ending + "end"
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#compose button') && !refresh.disabled")
        browser.evaluate(f"document.querySelector('#draft').value = {json.dumps(brief)};"
                         "document.querySelector('#compose button').click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        shown = browser.evaluate("preview.querySelector('pre').textContent")
        assert json.dumps(brief) in shown and "\u200b" not in shown and "\U000e0001" not in shown
        with srv.lock:
            job, = srv.chats.values()
            assert job["argv"][-1] == brief
        assert not check.calls
    finally:
        browser.close()


def test_omission_notice_survives_long_task():
    args = {"brief": ["b" * 900], "model": "m" * 385, "future": "v" * 600}
    op = {"project": "app", "executor": "run", "payload": args}
    text = grants._dialog(grant_actions._describe(op, {"mode": "read"}), "01234567")
    assert "omitted, see page" in text and text.endswith("#01234567")


def test_approved_command_with_unserializable_response_is_unknown(page):
    srv, _, _ = page
    with mock.patch.object(ui, "execute", return_value={"ok": True, "out": object(), "exit": 0}):
        code, out = confirm(srv, preview(srv))
    assert code == 200 and out["reason"] == "outcome_unknown"


def test_accept_preview_shows_the_inherited_joint_check(page):
    from ccx import plan_check
    from test_queue_accept import AcceptEnv
    srv, root, _ = page
    env = AcceptEnv()
    env.work, env.hub = root, srv.p.hub
    env.repo()
    item = env.piece("deliver alpha", {"alpha.txt": "alpha"})
    command = "python -V"
    queue.update(root, item, check=command, check_from=plan_check.FLAG)
    plan_check.mark_typed(srv.p, root, item, command)
    r = preview(srv, ["ccx", "q", "accept", item, "--cwd", str(root)])
    assert r["summary"].index(command) < r["summary"].index("deliver alpha")
    assert r["target"]["pieces"][item]["check"] == command
    out = confirm(srv, r)[1]
    wait_until(lambda: '"accepted"' in Path(out["log"]).read_text(encoding="utf-8"))
    assert next(iter(rows(srv).values()))["state"] == "done"


def test_changed_inherited_check_stops_before_merge(page):
    from ccx import accept
    from test_queue_accept import AcceptEnv
    srv, root, _ = page
    env = AcceptEnv()
    env.work, env.hub = root, srv.p.hub
    env.repo()
    item = env.piece("deliver", {"piece.txt": "done"})
    argv = ["ccx", "q", "accept", item, "--cwd", str(root)]
    r = preview(srv, argv)
    pin = r["target"]
    with mock.patch.object(accept, "planned_check", return_value={"check": "changed"}):
        with pytest.raises(grants.Refused, match="changed"):
            accept._accept(srv.p, config.load_config(srv.p), root, [item], False, None, False, False, None, pin)
    assert not (root / "piece.txt").exists()


@pytest.mark.parametrize("name", ["piece.txt", "a rather long name of a file " * 4 + ".txt"], ids=["short", "long"])
def test_a_copy_that_was_changed_after_the_preview_is_not_merged(page, name):
    """The page cuts what it says at 300 characters: the command to type is whole."""
    from test_queue_accept import AcceptEnv
    srv, root, _ = page
    env = AcceptEnv()
    env.work, env.hub = root, srv.p.hub
    env.repo()
    subprocess.run(["git", "config", "core.longpaths", "true"], cwd=root, check=True)             # Windows
    item = env.piece("deliver", {name: "done"})
    r = preview(srv, ["ccx", "q", "accept", item, "--cwd", str(root)])
    (Path(queue.load(root)["items"][item]["worktree"]) / name).write_text("other", encoding="utf-8")
    code, out = confirm(srv, r)
    assert code != 200 and name[:20] in str(out), out
    assert f"accept {item} --cwd {root}" in out["error"].replace("'", "").replace('"', ""), out
    assert not (root / name).exists()


def test_own_check_changed_after_the_preview_refuses_the_real_merge(page):
    from ccx import plan_check
    from test_queue_accept import AcceptEnv
    srv, root, _ = page
    env = AcceptEnv()
    env.work, env.hub = root, srv.p.hub
    env.repo()
    item = env.piece("deliver", {"piece.txt": "done"})
    r = preview(srv, ["ccx", "q", "accept", item, "--cwd", str(root)])
    queue.update(root, item, check="python -V", check_from=plan_check.FLAG)
    plan_check.mark_typed(srv.p, root, item, "python -V")
    out = confirm(srv, r)[1]
    gid, = rows(srv)
    wait_until(lambda: rows(srv)[gid]["state"] != "approved")
    assert (rows(srv)[gid]["state"], rows(srv)[gid]["why"]) == ("refused", "changed"), out
    assert not (root / "piece.txt").exists()


def test_preview_counts_interrupted_pieces(page):
    srv, root, _ = page
    queue.set_budget(root, 10)
    queue.add(root, "alpha", "inspect alpha", mode="read", to="codex")
    queue.update(root, "q1", status="doing")
    r = preview(srv, ["ccx", "q", "--cwd", str(root), "resume"])
    assert (r["ready_count"], r["interrupted_count"]) == (0, 1)
    assert "0 ready, 1 interrupted start again first" in r["summary"]


def test_merge_dialog_keeps_the_piece_and_reads_like_words(page):
    from test_queue_accept import AcceptEnv
    srv, root, _ = page
    env = AcceptEnv()
    env.work, env.hub = root, srv.p.hub
    env.repo()
    listed = env.piece("long " * 200, {"one.txt": "1"})
    queue.update(root, listed, check={"file_exists": "one.txt"}, check_from=None)
    unlisted = env.piece("second", {"two.txt": "2"})
    queue.update(root, unlisted, check="surprise --now", check_from=None)
    r = preview(srv, ["ccx", "q", "accept", listed, unlisted, "--cwd", str(root)])
    text = r["summary"]
    assert f"2 pieces: {listed}, {unlisted}" in text and "can write" not in text and "omitted" in text
    assert f"{listed} check one.txt exists" in text and f"{unlisted} check NOT run" in text
    assert r["target"]["pieces"][listed]["check"] != "one.txt exists"
    assert "surprise" in r["target"]["pieces"][unlisted]["check_says"]


def test_dialog_shows_no_flags_and_the_worktree_but_no_defaults():
    op = {"project": "app", "executor": "run", "payload": {
        "brief": ["task"], "role": "build", "effective_defaults": {"worktree": True}, "explicit": ["--no-worktree", "--role"],
        "worktree": False, "files": 0, "tier": "auto", "subagents": "auto"}}
    text = grant_actions._describe(op, {"mode": "write"})
    assert "--no-worktree" in text and all(x not in text for x in ("--files", "--tier", "--subagents"))
    op = {"project": "app", "executor": "resume", "payload": {"brief": ["task"], "run_id": "r1"}}
    assert "works in" in grant_actions._describe(op, {"mode": "write", "cwd": "app/.ccx/wt/r1"})


def test_verified_answer_followed_by_lock_failure_does_not_cool_down(page):
    srv, _, check = page
    first, second = preview(srv), preview(srv)

    def busy(gid, verifier, *, expected_hash):
        assert expected_hash == rows(srv)[gid]["hash"]
        assert verifier("pending") == grants.VERIFIED
        raise grants.Refused("lock")

    with mock.patch.object(grants.Guard, "approve", side_effect=busy):
        assert confirm(srv, first)[1]["error"] == "lock"
    assert confirm(srv, second)[1]["ok"] and len(check.calls) == 2


def test_short_single_line_description(page):
    srv, root, _ = page
    queue.set_budget(root, 60)
    for i in range(60):
        queue.add(root, f"title{i}\n\u202e \u0007", "task", mode="read", to="codex")
    op = ui_grants.op_for(srv.p, ["ccx", "q", "resume", "--cwd", str(root)], cli.parse)
    guard = grant_actions.guard(srv.p)
    target = guard.kinds["spend"].read_target(op)
    guard.kinds["spend"].read_target = lambda _: target
    op["project"] = "folder\n" + "a" * 900
    draft = guard.draft(**op, strength="verified")
    row = rows(srv)[draft["id"]]
    summary = row["summary"]
    assert len(summary.encode("utf-16-le")) <= 1024 and summary.endswith(row["hash"][:8])
    assert all(c not in summary for c in "\n\r\u202e\u0007")
    assert "60 pieces" in summary and "$60" in summary and "omitted" in summary
    assert f"{60 - summary.count('title')} pieces omitted" in summary
    assert "817 characters omitted" in summary
    assert "title0" in summary and "q resume" in summary


@pytest.mark.parametrize("op,target,words", [
    (dict(executor="q accept", payload=dict(ids=["q7"], check=None, into_protected=True)),
     dict(branch="main", tip="abcdef0123456789", pieces={"q7": {"title": "parser"}}),
     ["q accept", "into main abcdef01", "protected branch allowed", "q7 parser"]),
    (dict(executor="undo", payload=dict(run_id="r1", wrong=True, piece=None)), {}, ["undo", "r1", "mark the run wrong"]),
    (dict(executor="undo", payload=dict(run_id="r1", wrong=False, piece=2)), {}, ["restore files of piece 2"]),
    (dict(executor="q budget", payload=dict(usd=30.0)), dict(budget_usd=8.0), ["q budget", "$30"]),
    (dict(executor="q done", payload=dict(ids=["q7"], ok=False, notes=[])), dict(pieces={"q7": {"title": "parser"}}),
     ["q done", "reject", "q7 parser"]),
])
def test_dialog_names_what_is_decided(op, target, words):
    text = grant_actions._describe({"project": "/work/app", **op}, target)
    assert "/work/app" in text and all(w in text for w in words), text


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_browser_person_check(page, tmp_path, lang):
    srv, root, check = page
    settings.set_setting(srv.p, "ui.lang", lang)
    table = agent_words()[lang]
    release = threading.Event()
    check.answer = lambda: "verified" if release.wait(15) else "timeout"
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#decisions button') && !refresh.disabled")
        browser.evaluate("document.querySelector('#decisions button').click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        assert browser.evaluate("preview.querySelector('button').textContent") == table["af_verify"]
        gid, = rows(srv)
        assert rows(srv)[gid]["hash"][:8] in browser.evaluate("preview.innerText")
        browser.evaluate("preview.querySelector('button').click()")
        browser.wait_for("preview.querySelector('button').disabled")
        assert table["af_wait_system"] in browser.evaluate("receipt.textContent")
        release.set()
        browser.wait_for("!refresh.disabled")
        assert table["af_ran"] in browser.evaluate("receipt.textContent")
        assert len(check.calls) == 1 and rows(srv)[gid]["state"] == "done"
        check.available = False
        browser.call("Page.reload")
        browser.wait_for("!!document.querySelector('#draft') && !refresh.disabled")
        assert table["af_not_you"] in browser.evaluate("compose.innerText")
        assert not browser.evaluate("!!compose.querySelector('button')")
        browser.evaluate("draft.value = 'inspect alpha'; draft.dispatchEvent(new Event('input'))")
        browser.wait_for("compose.querySelectorAll('pre').length === 2")
        assert "ccx run --to codex" in browser.evaluate("compose.innerText")
        assert list(rows(srv)) == [gid]
    finally:
        release.set()
        browser.close()


@pytest.fixture
def undo_page(page, monkeypatch):
    """Synthetic plans, an unchanged tree and run record, no files to restore."""
    from ccx import workspace
    srv, root, check = page
    (srv.p.runs / "one" / "undo.json").write_text(json.dumps({"repo": str(root)}), encoding="utf-8")
    plan = {"restore": [f"file-{i}" for i in range(31)], "move_aside": ["new"], "unstage": ["new"]}
    changed = [{"path": name} for name in [*plan["restore"], "new", "other"]]
    monkeypatch.setattr(ui, "judge", lambda *_: {"changed": changed})
    monkeypatch.setattr(workspace, "undo", lambda *a, **k: dict(plan))
    monkeypatch.setattr(workspace, "_undo", lambda *a, **k: dict(plan))
    monkeypatch.setattr(grant_actions, "_undo_contents", lambda _: {"tree": "tree", "index": "index"})
    monkeypatch.setattr(srv, "find_button", lambda _: pagebuttons._btn("b_undo", ["ccx", "undo", "one", "--apply"]))
    return srv, check, plan


def test_undo_draft_cannot_replace_the_checked_plan(undo_page):
    from ccx import workspace
    srv, check, plan = undo_page
    changed = {**plan, "restore": [*plan["restore"][:-1], "other"]}
    with mock.patch.object(workspace, "_undo", return_value=changed):
        code, out = post(srv, "/api/act/prepare", {})
    assert code == 409 and "nonce" not in out
    assert not check.calls and not rows(srv)


def test_protected_undo_shows_even_the_last_file(undo_page):
    srv, _, plan = undo_page
    code, out = post(srv, "/api/act/prepare", {})
    assert code == 200, out
    draft, = rows(srv).values()
    assert draft["target"]["preview"] == plan
    assert out["undo"]["restore"] == plan["restore"]
    assert out["undo"]["move_aside"] == plan["move_aside"]


def test_protected_undo_names_what_git_ignores_and_stays(undo_page):
    """The page asks with that in words; what it is compared with later is the plan as git gave it."""
    srv, check, plan = undo_page
    plan["left_ignored"] = ["build.log"]
    code, r = post(srv, "/api/act/prepare", {})
    assert code == 200, r
    assert "build.log" in r["undo"]["not_checked"]
    with mock.patch.object(ui, "execute", return_value={"ok": True, "exit": 0}) as execute:
        assert confirm(srv, r)[0] == 200
    assert len(check.calls) == execute.call_count == 1


@pytest.mark.parametrize("change", [{"move_aside": ["new", "other"]}, {"unstage": []}, {"left_ignored": ["build.log"]}])
def test_undo_plan_changed_before_prompt_stops_without_approval(undo_page, change):
    srv, check, plan = undo_page
    code, r = post(srv, "/api/act/prepare", {})
    assert code == 200, r
    plan.update(change)
    with mock.patch.object(ui, "execute", return_value={"ok": True, "exit": 0}) as execute:
        code, out = confirm(srv, r)
    assert code == 409 and not check.calls, out
    execute.assert_not_called()
    assert confirm(srv, r)[0] == 409


@pytest.mark.parametrize("stage", ["probe", "startup", "draft", "no_index", "unreadable", "mode", "index"])
def test_manual_undo_requires_the_complete_current_plan(undo_page, stage, monkeypatch):
    srv, check, plan = undo_page
    if stage == "mode":
        settings.set_setting(srv.p, "ui.agent_friendly", "off")

    def change_and_fail(*args, **kwargs):
        plan["unstage"] = []
        raise OSError("private details")

    with mock.patch.object(ui, "execute") as execute:
        if stage in ("draft", "no_index"):
            if stage == "draft":
                monkeypatch.setattr(ui_grants, "draft", change_and_fail)
            else:
                monkeypatch.setattr(grant_actions, "_undo_contents", mock.Mock(side_effect=ValueError("no index")))
            code, out = post(srv, "/api/act/prepare", {})
        else:
            code, r = post(srv, "/api/act/prepare", {})
            assert code == 200, r
            check.available = stage in ("startup", "mode")
            if stage == "mode":
                assert "unstage" not in r["undo"]
                settings.set_setting(srv.p, "ui.agent_friendly", "on")
            elif stage == "startup":
                monkeypatch.setattr(personcheck, "verifier", change_and_fail)
            elif stage == "unreadable":
                monkeypatch.setattr(ui, "undo_preview", mock.Mock(side_effect=RuntimeError("private details")))
            elif stage == "index":
                monkeypatch.setattr(grant_actions, "_undo_contents", lambda _: {"tree": "tree", "index": "new"})
            else:
                plan["restore"][-1] = "other"
            code, out = confirm(srv, r)
            check.available = True
            assert confirm(srv, r)[0] == 409
        assert code == 409 and "preview again" in out["error"], out
        assert "copy" not in out and "nonce" not in out and "private details" not in str(out)
        execute.assert_not_called()
    assert not srv.pending and not check.calls and not srv.prompts.retry_at
    assert all(row["state"] == "drafted" for row in rows(srv).values())


@pytest.mark.parametrize("available", [False, True])
def test_manual_undo_keeps_an_unchanged_plan(undo_page, available):
    srv, check, _ = undo_page
    code, r = post(srv, "/api/act/prepare", {})
    assert code == 200, r
    check.available = available
    with mock.patch.object(personcheck, "verifier", return_value=None), mock.patch.object(ui, "execute") as execute:
        code, out = confirm(srv, r)
        assert code == 403 and out["copy"] == "ccx undo one --apply"
        assert confirm(srv, r)[0] == 409
        execute.assert_not_called()
    event, = [row for row in ledger.rows(srv.p) if row["type"] == "person_check_refused"]
    assert (event["route"], event["kind"]) == ("/api/act/run", "undo")
    assert not check.calls and not srv.prompts.retry_at


@pytest.mark.parametrize("route", ["act", "chat"])
def test_changed_during_preview_never_offers_a_command(page, route):
    srv, _, check = page
    with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", VERIFY)), \
            mock.patch.object(ui_grants, "_row", return_value={"target": {"changed_during_preview": "q1"}}):
        code, out = post(srv, f"/api/{route}/prepare", {"text": "inspect alpha"})
    assert code == 409 and "preview again" in out["error"], out
    assert "copy" not in out and "nonce" not in out
    assert not srv.pending and not srv.chats and not any(srv.preparing.values()) and not check.calls


@pytest.mark.parametrize("changed", [False, True])
def test_manual_queue_button_checks_the_previewed_items(page, changed):
    srv, root, check = page
    queue.set_budget(root, 8)
    queue.add(root, "alpha", "inspect alpha", to="codex", mode="read")
    argv = ["ccx", "q", "--cwd", str(root), "resume"]
    r = preview(srv, argv)
    if changed:
        queue.add(root, "beta", "inspect beta", to="codex", mode="write")
    check.available = False
    with mock.patch.object(ui, "execute") as execute:
        code, out = confirm(srv, r)
        if changed:
            assert code == 409 and "preview again" in out["error"] and "copy" not in out, out
        else:
            assert code == 403 and copied_argv(out["copy"]) == argv
        execute.assert_not_called()
    assert not check.calls and not srv.pending


@pytest.mark.parametrize("route", ["act", "chat"])
@pytest.mark.parametrize("step", ["prepare", "confirm"])
def test_manual_copy_requires_a_readable_draft(page, route, step):
    srv, _, check = page
    if step == "confirm":
        r = preview(srv) if route == "act" else post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
        check.available = False
    with mock.patch.object(ui_grants, "_row", side_effect=OSError("private details")):
        if step == "prepare":
            with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", VERIFY)):
                code, out = post(srv, f"/api/{route}/prepare", {"text": "inspect alpha"})
        else:
            code, out = confirm(srv, r, route)
    assert code == 409 and "preview again" in out["error"] and "copy" not in out, out
    assert "private details" not in str(out)
    assert not check.calls and not srv.pending and not srv.chats


@pytest.mark.parametrize("change", ["record", "expiry", "quoting"])
def test_manual_button_requires_a_current_preview_and_exact_arguments(page, change):
    srv, root, check = page
    r = preview(srv, [*VERIFY, "--note", "Read $HOME"] if change == "quoting" else VERIFY)
    if change == "record":
        put_run(srv.p.hub, "one", root, label="updated")
    with mock.patch.object(ui, "time", wraps=ui.time) as clock, mock.patch.object(ui, "execute") as execute:
        def unavailable():
            if change == "expiry":
                clock.time.return_value = r["expires"] + 1
            return None

        with mock.patch.object(personcheck, "verifier", side_effect=unavailable):
            code, out = confirm(srv, r)
        assert "copy" not in out and "nonce" not in out, out
        if change == "quoting":
            assert code == 403
        else:
            assert code == 409 and "preview again" in out["error"]
        assert confirm(srv, r)[0] == 409
        execute.assert_not_called()
    assert not check.calls and not srv.pending


@pytest.mark.parametrize("available", [True, False])
def test_chat_lost_verifier_offers_only_the_prepared_command(page, available):
    srv, _, check = page
    code, r = post(srv, "/api/chat/prepare", {"text": "inspect alpha"})
    assert code == 200, r
    check.available = available
    with mock.patch.object(personcheck, "verifier", return_value=None), mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, r, "chat")
        assert code == 403 and out["error"] == "person_check_unavailable"
        assert out.get("copy", "").startswith("ccx run") and "inspect alpha" in out["copy"]
        assert "--grant" not in out["copy"] and "nonce" not in out
        check.available = True
        assert confirm(srv, r, "chat")[0] == 409
        execute.assert_not_called()
    event, = [row for row in ledger.rows(srv.p) if row["type"] == "person_check_refused"]
    assert (event["route"], event["kind"]) == ("/api/chat/run", "spend")
    assert event["why"] == out["why"] and event["why"] and not check.calls


@pytest.mark.parametrize("chat", [True, False])
def test_last_preview_slot_is_reserved_before_drafting(page, monkeypatch, chat):
    srv, _, check = page
    jobs = srv.chats if chat else srv.pending
    jobs.update({str(i): {"until": float("inf")} for i in range(19)})
    monkeypatch.setattr(srv, "find_button", lambda _: pagebuttons._btn("b", VERIFY))

    def prepare():
        return (srv.prepare_chat({"text": "inspect alpha"}, preview=True) if chat
                else srv.prepare({}, preview=True))

    with mock.patch.object(ui_grants, "draft", side_effect=ValueError("bad draft")):
        with pytest.raises(LookupError, match="^preview unavailable: preview again$"):
            prepare()  # A failed draft must release the slot.

    draft = ui_grants.draft

    def competing(*args, **kwargs):
        assert not srv.lock.locked()
        with mock.patch.object(ui_grants, "draft", draft):
            with pytest.raises(LookupError, match="too many unconfirmed"):
                prepare()
        return draft(*args, **kwargs)

    with mock.patch.object(ui_grants, "draft", competing):
        r = prepare()
    with pytest.raises(LookupError, match="too many unconfirmed"):
        prepare()
    only, = rows(srv).values()
    assert only["hash"][:8] == r["fingerprint"] and not check.calls


def test_protected_chat_reports_its_grant_lifetime(page, monkeypatch):
    srv, _, _ = page
    now = 1_000_000
    clock = grants.Clock(wall=lambda: now)
    monkeypatch.setattr(grants, "Clock", lambda: clock)
    code, r = post(srv, "/api/chat/prepare", {"text": "inspect alpha"})
    assert code == 200, r
    assert r["ttl_s"] == r["expires"] - now == ui.ACT_TTL_S
    assert srv.chats[r["nonce"]]["until"] == r["expires"]
    settings.set_setting(srv.p, "ui.agent_friendly", "off")
    assert post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]["ttl_s"] == ui.CHAT_TTL_S


@pytest.mark.parametrize("route,kind", [("act", "verify"), ("chat", "spend")])
@pytest.mark.parametrize("step", ["status", "verifier"])
@pytest.mark.parametrize("error", [OSError, ImportError, ValueError, RuntimeError])
def test_verifier_setup_error_keeps_copy_and_refusal(page, route, kind, step, error):
    srv, _, check = page
    r = preview(srv) if route == "act" else post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
    with mock.patch.object(ui, "execute_chat" if route == "chat" else "execute") as execute:
        with mock.patch.object(personcheck, step, side_effect=error("private details")):
            code, out = confirm(srv, r, route)
        assert code == 403 and out["error"] == "person_check_unavailable"
        if route == "act":
            assert out["copy"] == "ccx verify one --ok 1"
        else:
            assert out["copy"].startswith("ccx run") and "inspect alpha" in out["copy"]
        assert "private details" not in str(out) and "--grant" not in out["copy"]
        assert confirm(srv, r, route)[0] == 409
        execute.assert_not_called()
    event, = [row for row in ledger.rows(srv.p) if row["type"] == "person_check_refused"]
    assert (event["route"], event["kind"], event["why"]) == (f"/api/{route}/run", kind, out["why"])
    assert not check.calls and not srv.prompts.retry_at


@pytest.mark.parametrize("step,provider", [("status", None), ("status", {"available": 1}),
                                         ("verifier", object()), ("verifier", lambda _: grants.VERIFIED)])
def test_incomplete_person_check_provider_keeps_the_command_manual(page, step, provider):
    srv, _, check = page
    r = preview(srv)
    with mock.patch.object(personcheck, step, return_value=provider), mock.patch.object(ui, "execute") as execute:
        code, out = confirm(srv, r)
        assert code == 403 and out["error"] == "person_check_unavailable"
        assert out["copy"] == "ccx verify one --ok 1"
        execute.assert_not_called()
    assert confirm(srv, r)[0] == 409
    assert not check.calls and not srv.prompts.retry_at


def test_person_check_probe_failure_shows_copy_only(page):
    srv, _, check = page
    with mock.patch.object(personcheck, "status", side_effect=ValueError("private details")):
        assert request(srv, "/api/person-check") == (200, {"available": False, "why": "unavailable"})
    assert not check.calls and not srv.prompts.retry_at
    assert not any(row["type"] == "person_check_refused" for row in ledger.rows(srv.p))


def test_undo_preview_includes_the_index_changes(undo_page):
    srv, _, plan = undo_page
    # Both a moved file and another spelling of a restored file can leave the index.
    plan.update(unstage=["new", "FILE-0"], aliases={"FILE-0": "file-0"})
    code, out = post(srv, "/api/act/prepare", {})
    assert code == 200, out
    assert out["undo"].get("unstage") == out["target"]["preview"]["unstage"] == ["new", "FILE-0"]


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_browser_undo_lists_index_changes_before_confirmation(undo_page, tmp_path, lang):
    srv, check, plan = undo_page
    plan.update(restore=["file-0"], unstage=["new", "FILE-0"], aliases={"FILE-0": "file-0"})
    settings.set_setting(srv.p, "ui.lang", lang)
    table = agent_words()[lang]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "undo")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        label = json.dumps(table["b_undo"])
        undo = f"[...tasks.querySelectorAll('button')].find(b => b.textContent.includes({label}))"
        browser.wait_for(f"!!{undo} && !refresh.disabled")
        browser.evaluate(f"{undo}.click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        groups = browser.evaluate("[...preview.querySelectorAll('p')].map(p => p.innerText)")
        assert table["undo_aside"] + "\nnew" in groups
        assert any(text.endswith("\nnew\nFILE-0") for text in groups), groups
        assert table["af_undo_unstage"] + "\nnew\nFILE-0" in groups
        check.available = False
        plan["unstage"] = []
        browser.evaluate("preview.querySelector('button').click()")
        browser.wait_for("!refresh.disabled && !preview.querySelector('button')")
        assert table["af_changed"] in browser.evaluate("receipt.innerText")
        assert not browser.evaluate("preview.querySelector('pre') !== null")
        assert not check.calls
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_browser_index_only_conflict_removes_the_old_command(undo_page, tmp_path, lang):
    srv, check, plan = undo_page
    settings.set_setting(srv.p, "ui.lang", lang)
    label = json.dumps(agent_words()[lang]["b_undo"])
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "conflict")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        undo = f"[...tasks.querySelectorAll('button')].find(b => b.textContent.includes({label}))"
        browser.wait_for(f"!!{undo} && !refresh.disabled")
        browser.evaluate(f"{undo}.click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        assert "--apply" in browser.evaluate("preview.querySelector('pre').textContent")
        plan["unstage"] = ["new", "staged-only"]
        with mock.patch.object(ui, "execute") as execute:
            browser.evaluate("preview.querySelector('button').click()")
            browser.wait_for("!refresh.disabled && !preview.querySelector('button')")
            execute.assert_not_called()
        assert check.available and not check.calls
        assert browser.evaluate("receipt.classList.contains('error')")
        assert not browser.evaluate("!!preview.querySelector('pre')")
        assert "--apply" not in browser.evaluate("preview.innerText + receipt.innerText")
    finally:
        browser.close()


@pytest.mark.parametrize("error", [ValueError, OSError, RuntimeError])
def test_undo_recheck_unavailable_discards_the_preview(undo_page, error):
    srv, check, _ = undo_page
    code, draft = post(srv, "/api/act/prepare", {})
    assert code == 200 and draft["fingerprint"]
    with mock.patch.object(ui, "undo_preview", side_effect=error("private details")), \
            mock.patch.object(ui, "execute") as execute:
        assert confirm(srv, draft) == (409, {"error": "preview unavailable: preview again"})
        execute.assert_not_called()
    assert not check.calls and not srv.pending
    assert [r["state"] for r in rows(srv).values()] == ["drafted"]


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("problem", ["expired", "unreadable"])
def test_browser_failed_undo_clears_the_command_but_keeps_the_reason(undo_page, tmp_path, lang, problem, monkeypatch):
    srv, check, plan = undo_page
    settings.set_setting(srv.p, "ui.lang", lang)
    table = agent_words()[lang]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "invalid")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        label = json.dumps(table["b_undo"])
        undo = f"[...tasks.querySelectorAll('button')].find(b => b.textContent.includes({label}))"
        browser.wait_for(f"!!{undo} && !refresh.disabled")
        browser.evaluate(f"{undo}.click()")
        browser.wait_for("!!preview.querySelector('button') && !refresh.disabled")
        assert "--apply" in browser.evaluate("preview.querySelector('pre').textContent")
        if problem == "expired":
            clock = grants.Clock()
            monkeypatch.setattr(grants, "Clock", lambda: clock)
            draft, = rows(srv).values()

            def approved_too_late():
                plan["unstage"] = ["new", "staged-only"]
                clock.wall = lambda: draft["until_wall"] + 1
                return grants.VERIFIED

            check.answer = approved_too_late
            expected = table["af_err_expired"]
        else:
            monkeypatch.setattr(ui, "undo_preview", mock.Mock(side_effect=ValueError("private details")))
            expected = table["af_err_preview"]
        with mock.patch.object(ui, "execute") as execute:
            browser.evaluate("preview.querySelector('button').click()")
            browser.wait_for("!refresh.disabled && !preview.querySelector('button')")
            execute.assert_not_called()
        assert len(check.calls) == int(problem == "expired")
        if problem == "expired":
            refusal, = rows(srv).values()
            assert refusal["state"] == "refused" and refusal["why"] == "expired"
        assert browser.evaluate("receipt.classList.contains('error')")
        assert expected in browser.evaluate("receipt.innerText")
        text = browser.evaluate("preview.innerText + receipt.innerText")
        assert "--apply" not in text and "private details" not in text
        assert not browser.evaluate("!!preview.querySelector('pre')")
    finally:
        browser.close()


def test_replacing_a_chat_folder_during_the_prompt_rejects_the_grant(page):
    srv, root, check = page
    r = post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
    gid, = rows(srv)

    def move_folder():
        root.rename(root.with_name("moved"))
        root.mkdir()
        return grants.VERIFIED

    check.answer = move_folder
    with mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, r, "chat")
        execute.assert_not_called()
    assert check.calls == [r["summary"]]
    assert code == 200 and not out["ok"] and out["reason"] == "changed" and "copy" not in out
    assert rows(srv)[gid]["state"] == "refused"


def test_unavailable_role_before_prompt_invalidates_the_preview(page):
    srv, root, check = page
    daily_role(root)
    r = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read parser"})[1]
    before = rows(srv)
    with mock.patch.object(srv, "role_preview", side_effect=RuntimeError("private details")), \
            mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, r, "chat")
        assert code == 409 and out == {"error": "role configuration or template changed: preview again"}
        assert confirm(srv, r, "chat")[0] == 409
        execute.assert_not_called()
    assert rows(srv) == before and not check.calls and not ui.board.entries(root)


def test_chat_cancel_does_not_start_or_post(page):
    srv, root, check = page
    check.answer = "cancelled"
    r = post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
    with mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, r, "chat")
        assert code == 403 and out["error"] == "not_verified"
        assert confirm(srv, r, "chat")[0] == 409
        execute.assert_not_called()
    row, = rows(srv).values()
    assert (row["state"], row["answer"]) == ("refused", "cancelled")
    assert check.calls == [r["summary"]] and not ui.board.entries(root)


@pytest.mark.parametrize("change", ["defaults", "removed", "template", "unavailable"])
def test_chat_role_change_in_the_prompt_requires_another_preview(page, change, monkeypatch):
    srv, root, check = page
    template = root / ".ccx" / "briefs" / "templates" / "build.md"
    if change == "template":
        template.parent.mkdir(parents=True, exist_ok=True)
        template.write_text("First instructions: {task}", encoding="utf-8")
    path = daily_role(root, '[roles.defaults.build]\nmode="read"\n')
    r = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read parser"})[1]
    gid, = rows(srv)
    original = ui_grants.op_for(srv.p, r["argv"], cli.parse)

    def change_role():
        if change == "template":
            template.write_text("Other instructions: {task}", encoding="utf-8")
        elif change == "removed":
            path.write_text("[roles]\n", encoding="utf-8")
        elif change == "unavailable":
            monkeypatch.setattr(srv, "role_preview", mock.Mock(side_effect=RuntimeError()))
        else:
            daily_role(root, '[roles.defaults.build]\nmode="write"\n')
        return grants.VERIFIED

    check.answer = change_role
    with mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, r, "chat")
        assert confirm(srv, r, "chat")[0] == 409
        execute.assert_not_called()
    assert check.calls == [r["summary"]] and not ui.board.entries(root)
    final = rows(srv)[gid]
    assert (final["state"], final.get("why")) == ("refused", "changed"), out
    assert code == 200 and not out["ok"] and out["reason"] == "changed" and out["grant_state"] == "refused"
    if change == "template":
        template.write_text("First instructions: {task}", encoding="utf-8")
    daily_role(root, '[roles.defaults.build]\nmode="read"\n')
    with pytest.raises(grants.Refused, match="not_approved"):
        grant_actions.guard(srv.p).peek(gid, expect=original)


def test_chat_confirmation_binds_one_of_two_commands(page):
    srv, _, check = page
    first = post(srv, "/api/chat/prepare", {"text": "inspect alpha"})[1]
    gid, = rows(srv)
    other = post(srv, "/api/chat/prepare", {"text": "inspect beta"})[1]
    other_gid, = rows(srv).keys() - {gid}
    with mock.patch.object(ui, "execute_chat", return_value={"ok": False, "exit": 2}) as execute:
        code, out = post(srv, "/api/chat/run", {"nonce": first["nonce"], "grant": other_gid, "argv": other["argv"]})
    assert code == 200 and not out["ok"] and out["reason"] == "not_executed"
    assert check.calls == [first["summary"]]
    execute.assert_called_once()
    assert execute.call_args.args[1] == ["ccx", "run", "--grant", gid, *first["argv"][2:]]
    assert rows(srv)[other_gid]["state"] == "drafted"
    with pytest.raises(grants.Refused, match="mismatch"):
        grant_actions.guard(srv.p).peek(gid, expect=ui_grants.op_for(srv.p, other["argv"], cli.parse))


def test_role_recheck_precedes_approval_and_runs_outside_the_ledger_lock(page, monkeypatch):
    srv, root, check = page
    daily_role(root)
    r = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read parser"})[1]
    gid, = rows(srv)
    seen, role_preview = [], srv.role_preview

    def observe(*args):
        if check.calls:
            seen.append(ui_grants._row(srv.p, gid, wait=0)["state"])
        return role_preview(*args)

    def fake_child(p, argv, folder):
        guard = grant_actions.guard(p)
        op = ui_grants.op_for(p, argv, cli.parse)
        guard.kinds[op["kind"]].execute = lambda payload: {"exit": 0}
        guard.consume(gid, expect=op)
        return {"ok": True, "exit": 0}

    monkeypatch.setattr(srv, "role_preview", observe)
    monkeypatch.setattr(ui, "execute_chat", fake_child)
    code, out = confirm(srv, r, "chat")
    assert code == 200 and out["ok"] and out["grant_state"] == "done", out
    assert seen == ["verifying"]
    assert confirm(srv, r, "chat")[0] == 409 and check.calls == [r["summary"]]


def test_role_prompt_mismatched_grant_cannot_change_either_command(page):
    srv, root, check = page
    daily_role(root)
    r = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read parser"})[1]
    other = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read tests"})[1]
    before = rows(srv)
    # Simulate a server mix-up. A client-supplied grant ID is ignored.
    srv.chats[r["nonce"]]["gid"] = srv.chats[other["nonce"]]["gid"]
    with mock.patch.object(ui, "execute_chat", return_value={"ok": False, "exit": 2}) as execute:
        code, out = confirm(srv, r, "chat")
        assert code == 403 and out["error"] == "mismatch"
        execute.assert_not_called()
    assert not check.calls and rows(srv) == before


@pytest.mark.parametrize("state", ["consuming", "done", "unknown"])
def test_role_prompt_does_not_reopen_a_used_grant(page, state):
    srv, root, check = page
    daily_role(root)
    r = post(srv, "/api/chat/prepare", {"role": "build", "task": "Read parser"})[1]
    gid, = rows(srv)
    grant_actions.guard(srv.p).approve(gid, check)
    path = grants.ledger_path(srv.p)
    with grants.ledger_lock(path):
        grants.append_row(path, {"id": gid, "state": "consuming"})
        if state != "consuming":
            grants.append_row(path, {"id": gid, "state": state})
    before = rows(srv)
    with mock.patch.object(ui, "execute_chat") as execute:
        code, out = confirm(srv, r, "chat")
        assert code == 403 and out["error"] == "wrong_state"
        execute.assert_not_called()
    assert len(check.calls) == 1 and rows(srv) == before


@pytest.mark.parametrize("stage,expected", [("prompt", "not_verified"), ("ledger", "verification_error")])
def test_prompt_and_ledger_errors_are_not_startup_failures(page, stage, expected):
    srv, _, check = page
    r = preview(srv)
    failure = (mock.patch.object(grants, "append_row", side_effect=OSError()) if stage == "ledger" else
               mock.patch.object(check, "answer", ImportError()))
    with failure, mock.patch.object(ui, "execute") as execute:
        code, out = confirm(srv, r)
        assert code == 403 and out["error"] == expected and "copy" not in out
        execute.assert_not_called()
    assert not any(e["type"] == "person_check_refused" for e in ledger.rows(srv.p))


def test_preview_and_receipt_show_the_same_literal_as_the_argument(page):
    srv, _, _ = page
    r = preview(srv, [*VERIFY, "--note", "Read $HOME"])
    assert '"Read $HOME"' in r["cmd"]
    code, out = confirm(srv, r)
    assert code == 200 and out["ok"], out
    assert out["cmd"] == r["cmd"] and "copy" not in out


def button_argv(srv, root, command):
    """A button command that starts an agent, and the folder that agent would work in."""
    if command == "run":
        return ["ccx", "run", "--mode", "write", "--cwd", str(root), "--to", "codex", "--tier", "T1", "--review",
                "off", "inspect alpha"], root
    if command == "queue":
        queue.add(root, "alpha", "inspect alpha", to="codex", mode="read", minutes=5)
        queue.set_budget(root, 8)
        return ["ccx", "q", "--cwd", str(root), "resume"], root
    cwd = folder = root
    if command not in ("resume", "let_it_edit", "after"):          # in a ccx worktree beside the repository
        cwd = folder = root.parent / workspace.SIBLING_WORKTREE_DIR / root.name / "one"
        folder.mkdir(parents=True)
        if command == "resume_repository":            # the worktree stays, the repository behind it is replaced
            folder = root
    run = time.strftime("%Y%m%d-%H%M%S-one") if command == "queue_doing" else "one"
    put_run(srv.p.hub, run, cwd, session_id="session", brief="inspect alpha", label="q:q1")
    if command in ("queue_worktree", "queue_doing"):  # the piece that `q resume` goes on with was cut off there
        argv, _ = button_argv(srv, root, "queue")
        queue.update(root, "q1", **({"status": "doing", "live": run} if command == "queue_doing" else
                                    {"run": "one", "resume": True}))
        return argv, folder
    if command in ("let_it_edit", "after"):            # with the folder as the button has it, and typed without
        (srv.p.runs / "one" / "brief.md").write_text("inspect alpha", encoding="utf-8")   # what the yes is bound to
        argv = needsyou._act({**ledger.load_run(srv.p, "one"), "kind": "needs_write", "ok": False}, None, time.time(), None)["buttons"][1]["argv"]
        return argv if command == "let_it_edit" else ["ccx", "run", "--after", "one", "--mode", "write", "go on"], folder
    return ["ccx", "resume", "one", "go on"], folder


def replace_folder(folder, change="new_folder"):
    """Another directory at the same path, with the same files, so only its identity differs."""
    if change == "deleted":                           # ext4 and tmpfs give the freed number to the next folder
        kept = folder.with_name("kept")
        shutil.copytree(folder, kept)
        shutil.rmtree(folder)
        folder.mkdir()
        shutil.copytree(kept, folder, dirs_exist_ok=True)
        return
    old = folder.rename(folder.with_name(folder.name + "-original"))
    target = folder.with_name("other") if change == "redirect" else folder
    shutil.copytree(old, target)
    if change == "redirect":
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(folder))
        else:
            folder.symlink_to(target, target_is_directory=True)


FOLDER_BUTTONS = ["run", "resume", "resume_worktree", "resume_repository", "queue", "queue_worktree",
                  "queue_doing", "let_it_edit", "after"]


@pytest.mark.parametrize("command", FOLDER_BUTTONS)
def test_replacing_a_buttons_folder_during_the_prompt_rejects_the_grant(page, command):
    srv, root, check = page
    argv, folder = button_argv(srv, root, command)
    r = preview(srv, argv)
    gid, = rows(srv)

    def swap():
        replace_folder(folder)
        return grants.VERIFIED

    check.answer = swap
    with mock.patch.object(ui, "execute") as execute:
        code, out = confirm(srv, r)
        execute.assert_not_called()
    assert check.calls == [r["summary"]]
    assert code == 403 and out == {"error": "changed"}
    assert rows(srv)[gid]["state"] == "refused"


@pytest.mark.parametrize("change", ["new_folder", "deleted", "redirect"])
@pytest.mark.parametrize("mode", ["on", "off"])
def test_a_buttons_folder_replaced_after_the_preview_is_refused_before_any_prompt(page, mode, change):
    srv, root, check = page
    settings.set_setting(srv.p, "ui.agent_friendly", mode)
    r = preview(srv, button_argv(srv, root, "run")[0])
    replace_folder(root, change)
    with mock.patch.object(ui, "execute") as execute:
        code, out = confirm(srv, r)
        execute.assert_not_called()
    assert code == 409 and out == {"error": "content changed: preview again"}
    assert not check.calls


def test_no_copied_command_for_a_buttons_replaced_folder(page):
    """The person check cannot be used: the page offers the command to copy, but not for another folder."""
    srv, root, check = page
    argv, _ = button_argv(srv, root, "run")
    kept = preview(srv, argv)
    swapped = preview(srv, argv)
    check.available = False
    code, out = confirm(srv, kept)
    assert code == 403 and "inspect alpha" in out["copy"]
    replace_folder(root)
    code, out = confirm(srv, swapped)
    assert code == 409 and "copy" not in out


def test_a_chat_folder_deleted_and_made_again_is_refused(page):
    srv, root, check = page
    code, r = post(srv, "/api/chat/prepare", {"text": "ccx run --to codex --tier T1 --review off -- inspect alpha"})
    assert code == 200, r
    replace_folder(root, "deleted")
    code, _ = confirm(srv, r, "chat")
    assert code == 409 and not check.calls


def test_an_unreadable_run_of_one_piece_does_not_block_the_queue(page):
    srv, root, _ = page
    argv, _ = button_argv(srv, root, "queue_worktree")
    (srv.p.runs / "one" / "run.json").write_text("{", encoding="utf-8")
    assert list(srv._bind_folders(argv)["folders"]) == [str(root)]


@pytest.mark.parametrize("kind", ["pending", "chats"])
def test_an_expired_preview_is_dropped_without_another_preview(page, kind):
    srv, _, _ = page
    jobs = getattr(srv, kind)
    with srv.lock:
        jobs.update(old={"until": time.time() - 1}, new={"until": time.time() + 60})
    wait_until(lambda: "old" not in jobs)
    assert "new" in jobs


def test_a_used_preview_lets_go_of_its_folder(page):
    srv, root, _ = page
    job = srv._bind_folders(button_argv(srv, root, "run")[0])
    fds = list(job["held"].fds)
    assert bool(fds) == (os.name == "posix")
    del job
    for fd in fds:
        with pytest.raises(OSError):
            os.fstat(fd)


@pytest.mark.parametrize("broken", ["folder", "record"])
def test_a_button_whose_folder_cannot_be_looked_at_has_no_preview(page, broken):
    srv, root, _ = page
    argv, folder = button_argv(srv, root, "resume_worktree")
    if broken == "folder":
        folder.rmdir()
    with mock.patch.object(srv, "find_button", return_value={"argv": argv, "person": True, "label": "b_x",
                                                             "spends": True}):
        if broken == "record":
            (srv.p.runs / "one" / "run.json").write_text("{", encoding="utf-8")
        code, out = post(srv, "/api/act/prepare", {})
    assert code == 409 and "nonce" not in out
    assert out["error"] == ("the folder this task works in is not there" if broken == "folder"
                            else "preview unavailable: preview again")


@pytest.mark.parametrize("command", FOLDER_BUTTONS)
def test_a_button_still_runs_in_its_unchanged_folder(page, command):
    srv, root, check = page
    argv, folder = button_argv(srv, root, command)
    r = preview(srv, argv)

    def work():
        (folder / "new.txt").write_text("a change inside the folder", encoding="utf-8")
        return grants.VERIFIED

    check.answer = work
    with mock.patch.object(ui, "execute", return_value={"started": True, "ok": True}) as execute, \
            mock.patch.object(ui.ui_grants, "result", side_effect=lambda p, gid, out: out):
        code, out = confirm(srv, r)
    assert code == 200 and out["ok"], out
    assert execute.call_count == 1


@pytest.mark.parametrize("words", [["ui"], ["ui", "--overview"], ["demo"]])
def test_the_page_is_started_with_the_command_lines_own_parser(words, monkeypatch, tmp_path):
    """Without it a button that needs the person's check could not be read, so it would be refused (#1589)."""
    seen = []

    class Started(Exception):
        pass

    def start(*a, parse=None, **k):
        seen.append(parse)
        raise Started
    monkeypatch.setattr(ui, "UI", start)
    monkeypatch.setattr("ccx.demo.build", lambda base: config.paths())
    monkeypatch.setattr("ccx.demo.env", lambda base: {})
    with pytest.raises(Started):
        cli.main([*words, "--no-open"])
    assert seen == [cli.parse]


def test_a_page_without_the_parser_checks_no_command():
    with pytest.raises(ValueError, match="without the command line's parser"):
        ui_grants.op_for(config.paths(), ["ccx", "verify", "r1", "--ok", "1"], None)


def test_a_page_without_the_parser_hands_out_nothing_to_confirm(page, monkeypatch):
    srv, _, check = page
    monkeypatch.setattr(srv, "parse", None)
    with mock.patch.object(srv, "find_button", return_value=pagebuttons._btn("b", VERIFY)):
        code, out = post(srv, "/api/act/prepare", {})
    assert code != 200 and "nonce" not in out and not out.get("copy")
    assert not rows(srv) and not check.calls and not ledger.load_run(srv.p, "one").get("verdict")
