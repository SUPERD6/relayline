"""Verified dashboard actions (#1358). Real loopback server and child ccx, disposable hub, fake person and agents."""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import pytest

from ccx import config, grant_actions, grants, ledger, personcheck, queue, ui, ui_grants
from test_ccx import FAKES
from test_ui import put_run
from test_ui_agent_mode_1356 import agent_words, server  # noqa: F401
from test_ui_board import post
from test_ui_runs import HeadlessBrowser, daily_role, request

VERIFY = ["ccx", "verify", "one", "--ok", "1"]
FORGED = {"verified": True, "grant": "other", "argv": ["ccx", "verify", "one", "--ok", "0"]}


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
    put_run(server.p.hub, "one", root)
    config.set_setting(server.p, "ui.agent_friendly", "on")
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
    with mock.patch.object(srv, "find_button", return_value=ui._btn("b", argv)):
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


def test_refused_child_does_not_report_background_success(page):
    srv, root, _ = page
    queue.add(root, "alpha", "inspect alpha", to="codex", mode="read", minutes=5)
    queue.set_budget(root, 8)
    r = preview(srv, ["ccx", "q", "--cwd", str(root), "resume"])
    queue.update(root, "q1", brief="changed")
    out = confirm(srv, r)[1]
    assert not out["ok"] and not out["started"] and out["reason"] == "changed"
    log = Path(out["log"])
    wait_until(lambda: '"delegated"' in log.read_text(encoding="utf-8"))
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
        with mock.patch.object(srv, "find_button", return_value=ui._btn(label, ["ccx", "resume", "one", *extra])):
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
    with mock.patch.object(srv, "find_button", return_value=ui._btn("b", ["ccx", "q", "--cwd", str(root), "resume"])):
        code, out = post(srv, "/api/act/prepare", {})
    assert code == 403 and "q ls" in out["why"] and out["copy"]
    assert not rows(srv)


def test_unavailable_and_invalid_batch_are_copy_only(page):
    srv, root, check = page
    with mock.patch.object(srv, "find_button", return_value=ui._btn("b", ["ccx", "q", "--cwd", str(root), "resume"])):
        code, out = post(srv, "/api/act/prepare", {})
        assert code == 403 and "q budget" in out["why"] and out["copy"]
    check.available = False
    with mock.patch.object(srv, "find_button", return_value=ui._btn("b", VERIFY)):
        code, out = post(srv, "/api/act/prepare", {})
        assert code == 403 and out["copy"] and "nonce" not in out
    assert post(srv, "/api/chat/prepare", {"text": "hello"})[0] == 403
    assert not rows(srv)
    check.available = True
    r = preview(srv)
    check.available = False
    assert confirm(srv, r)[0] == 403
    assert not check.calls and not ledger.load_run(srv.p, "one").get("verdict")


def test_off_stays_two_clicks_and_old_nonces_cannot_upgrade(page):
    srv, _, check = page
    config.set_setting(srv.p, "ui.agent_friendly", "off")
    r = preview(srv)
    assert "summary" not in r and not rows(srv)
    assert confirm(srv, r)[1]["ok"]
    old = preview(srv)
    config.set_setting(srv.p, "ui.agent_friendly", "on")
    assert confirm(srv, old)[0] == 403
    assert not check.calls and not rows(srv)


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


def test_short_single_line_description(page):
    srv, root, _ = page
    queue.set_budget(root, 60)
    for i in range(60):
        queue.add(root, f"title{i}\n\u202e \u0007", "task", mode="read", to="codex")
    op = grant_actions.op_for(srv.p, ["ccx", "q", "resume", "--cwd", str(root)])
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
    config.set_setting(srv.p, "ui.lang", lang)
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
        assert "ccx run --to codex" in browser.evaluate("compose.innerText")
        assert list(rows(srv)) == [gid]
    finally:
        release.set()
        browser.close()
