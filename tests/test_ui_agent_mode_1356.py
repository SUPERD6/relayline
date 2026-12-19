"""#1356: the ordinary page is frozen, the opt-in page uses the same two-click actions."""
import hashlib
import json
import os
import re
import shutil
import threading
from unittest import mock

import pytest

from ccx import config, queue, ui, workspace
from test_ccx import Env
from test_ui import EVIL, get, put_run
from test_ui_conv import machine_six
from test_ui_runs import HeadlessBrowser, request


# Frozen from the served b598780 checkout. Git may check these out with LF or CRLF.
STATIC = {
    "index.html": ("20603f5c7efc6e2712e48d92b95ac7dfda7fda3305c89254a04e0c8def169a04",
                   "c1566e1fe3ba198add46995874a4b969a832ac7924dc26bb35593c30eb0f3abf"),
    "app.js": ("c3d912178dfd5025ac71162639eca2b929e010ab8564e7b23a19fe1785d8ed9f",
               "d0b6b4dc2249b15ea8e6269de99c9348f4fdcce4ff749bc225d90ebc7b1b5221"),
    "app.css": ("067db16d6e73ad112ec32785cc5cf291d044c635383349411dbcb00c2f0f396f",
                "eb977e5453ac3e5cb71231af621dc1fee94d7870317c5ced5b341cd9dc405778"),
    "strings.json": ("6c9c965c4ffe6a290736ec052a8fe8249097a12356bad12a45b1052a492de82e",
                     "4ac4386b0d1bfcfc64c62527990a5de4584973cb29f0293b3bdaca121bd3890e"),
}


@pytest.fixture
def server():
    srv = ui.UI(config.paths())
    thread = threading.Thread(target=srv.serve, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.stop()
        thread.join(5)


def test_off_snapshot(server, monkeypatch):
    for name, hashes in STATIC.items():
        status, _, body = get(server, "/" if name == "index.html" else "/" + name)
        assert status == 200
        assert hashlib.sha256(body.encode()).hexdigest() == hashes[int(b"\r\n" in (ui.STATIC / name).read_bytes())]
    # Empty hub. Freeze the clock, timezone-dependent totals and machine-specific readers.
    monkeypatch.setattr(ui, "today_view", lambda *args: {})
    monkeypatch.setattr(ui, "quota_view", lambda *args: [])
    monkeypatch.setattr(ui, "month_view", lambda *args: None)
    monkeypatch.setattr(ui, "measured_ref", lambda *args: None)
    monkeypatch.setattr(ui, "start_hint", lambda: {})
    with mock.patch.object(ui, "time", wraps=ui.time) as clock:
        clock.time.return_value = 1750000000
        status, _, body = get(server, "/api/data", server.token)
    assert status == 200
    assert body == (
        '{"v": 1, "generated": 1750000000, "lang": null, "poll_s": 3, "beat_s": 10, "demo": false, '
        '"billing": {"mode": "api"}, "start": {}, "projects": [], "running": [], "quota": [], "leads": [], '
        '"agents": [], "maps": [], "measured_ref": null, "discussions": [], "conversations": [], "track": {}, '
        '"track_min": 5, "suggestions": [], "suggestions_total": 0, "others": [], "others_total": 0, '
        '"month": null, "inbox": 0, "today": {}, "week": {"usd": 0, "quota_units": 0, "cash_usd": 0, '
        '"runs": 0, "verdicts": 0, "verdicts_needed": 30}}'
    )


class TestSwitch(Env):
    def test_cli(self):
        for value, expected in (("on", True), ("off", False)):
            result = self.ccx("config", "set", "ui.agent_friendly", value)
            assert result.returncode == 0, result.stderr
            assert config.load_config(config.Paths(self.hub))["ui"]["agent_friendly"] is expected


def test_settings_switch_is_scoped_and_protected(server):
    path = "/api/agent-friendly"
    assert request(server, path)[1] == {"enabled": False, "lang": None}
    assert request(server, path, token=False)[0] == 403
    assert request(server, path, {"enabled": True}, token=False)[0] == 403
    assert request(server, path, {"enabled": True}, origin=False)[0] == 403
    for invalid in ({"enabled": "true"}, {"enabled": True, "lang": "en"}, {"enabled": 1}):
        assert request(server, path, invalid)[0] == 400
    assert "/agent.js" in request(server, "/settings")[1]
    config.set_setting(server.p, "ui.lang", "zh")
    for enabled in (True, False):
        assert request(server, path, {"enabled": enabled}) == (200, {"enabled": enabled})
        assert request(server, path)[1] == {"enabled": enabled, "lang": "zh"}
        assert ("af_codex" in request(server, "/strings.json")[1]["zh"]) is enabled
        for route in ("/", "/index.html"):
            html = request(server, route)[1]
            assert ("/agent.js" in html) is enabled
            assert ("/app.js" in html) is not enabled
        assert request(server, "/api/data")[1]["lang"] == "zh"


def test_every_key_in_both_languages():
    words = json.loads(ui._static("strings.json"))
    assert words["zh"].keys() == words["en"].keys()
    js = ui._static("agent.js").decode()
    html = ui._static("agent.html").decode()
    assert "innerHTML" not in js
    for lang in ("zh", "en"):
        table = words[lang]
        for key, value in table.items():
            assert value and (not isinstance(value, str) or value.strip()), key
        for key in re.findall(r'"(af_\w+)"', js + html):
            assert key in table
        labels = [table["af_" + k] for k in ("codex", "claude", "refresh", "confirm", "spend", "send", "disable")]
        assert len(set(labels)) == len(labels)


BROWSER = os.environ.get("CCX_UI_BROWSER") or shutil.which("chromium") or shutil.which("google-chrome")


@pytest.mark.skipif(not BROWSER, reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_buttons_and_receipts_in_browser(server, tmp_path, lang, monkeypatch):
    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)
    for rid in ("one", "two"):
        put_run(server.p.hub, rid, root, brief=EVIL, review={"verdict": "pass", "by": "claude"})
    queue.add(root, "Queue", "task")
    queue.set_budget(root, 10)
    queue.update(root, "q1", cost_usd=2)
    machine_six(root)
    config.set_setting(server.p, "ui.lang", lang)
    config.set_setting(server.p, "ui.agent_friendly", "on")
    table = json.loads(ui._static("strings.json"))[lang]
    # Use the real HTTP handlers and previews, stopping at the process boundary.
    launched = []

    def fake_chat(p, argv, cwd):
        launched.append((argv, cwd))
        return {"ok": True, "started": True, "run_id": "demo-123", "action": "demo-123"}

    monkeypatch.setattr(ui, "execute_chat", fake_chat)
    monkeypatch.setattr(ui, "execute", lambda *a, **kw: {"ok": True, "exit": 0})
    browser = HeadlessBrowser(BROWSER, tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": server.url})
        browser.wait_for("!!document.querySelector('#progress button')")
        evaluate = browser.evaluate
        assert evaluate("document.documentElement.lang") == lang
        assert table["rv_pass"] in evaluate("reviews.innerText")
        assert "$8.00" in evaluate("budget.innerText")
        assert EVIL in evaluate("tasks.innerText")
        assert evaluate("document.querySelector('img,script:not([src])') === null")
        # One server failure per button, including each dynamically created confirmation.
        evaluate("""window.actual = fetch;
            window.fetch = (url, opts) => window.fail && !url.includes('/alive')
              ? Promise.resolve(new Response('{"error":"refused"}', {status:409})) : actual(url, opts);
            window.buttons = () => [...document.querySelectorAll('button')].filter(b => b.getClientRects().length);
            window.labels = () => buttons().map(b => b.innerText.trim());
            window.clickButton = async (label, fail) => {
              window.fail = fail;
              const target = buttons().find(b => b.innerText.trim() === label);
              target.click();
              const immediate = receipt.textContent;
              while (target.disabled) await new Promise(resolve => setTimeout(resolve, 5));
              window.fail = false;
              return [immediate, receipt.textContent];
            }; true""")
        draft = "Don't treat --mode write as flags"
        evaluate(f"draft.value = {json.dumps(draft)}")
        evaluate("document.querySelectorAll('input').forEach(i => i.value = '5')")
        evaluate("document.querySelectorAll('#decisions textarea').forEach(i => i.value = 'Continue')")

        def labels():
            visible = evaluate("labels()")
            assert all(visible) and len(set(visible)) == len(visible)
            return visible

        def click(label, fail):
            immediate, final = evaluate(f"clickButton({json.dumps(label)}, {json.dumps(fail)})")
            assert immediate.startswith(table["af_started"].split("{")[0])
            if fail:
                assert final == table["af_failed"].replace("{reason}", "refused")
            else:
                assert final.startswith(tuple(table[k].split("{")[0] for k in ("af_done", "af_started"))), final
            assert evaluate("receipt.textContent") == final
            return final

        initial = labels()
        assert table["af_codex"] in initial and len(initial) >= 10
        confirmations = set()
        for label in initial:
            click(label, True)
            click(label, False)
            if label in (table["af_refresh"], table["af_disable"]):
                continue
            confirm, = set(labels()) - set(initial)
            confirmations.add(confirm)
            click(confirm, True)
            click(label, False)
            result = click(confirm, False)
            if label == table["af_codex"]:
                assert "demo-123" in result
                argv, cwd = launched[-1]
                assert workspace.canonical(cwd) == workspace.canonical(root)
                assert argv[-1] == draft and argv[argv.index("--to") + 1] == "codex"
                assert argv[argv.index("--mode") + 1] == "read"
        assert confirmations == {table[k] for k in ("af_confirm", "af_spend", "af_send")}
        click(table["af_enable"], True)
        click(table["af_enable"], False)
        # A confirmation is bound to the draft, and an HTTP 200 alone is not a success.
        click(table["af_codex"], False)
        evaluate("draft.value = 'Changed'; draft.dispatchEvent(new Event('input', {bubbles:true}))")
        assert not evaluate("!!document.querySelector('#preview button')")
        monkeypatch.setattr(ui, "execute_chat", lambda *a: {"ok": False, "error": EVIL})
        click(table["af_codex"], False)
        error = evaluate(f"clickButton({json.dumps(table['af_spend'])}, false)")[1]
        assert error == table["af_failed"].replace("{reason}", EVIL)
        assert evaluate("document.querySelector('img,script:not([src])') === null")
        server.demo = True
        demo = click(table["af_codex"], False)
        assert table["af_demo"] in demo and table["af_spend"] not in labels()
    finally:
        browser.close()
