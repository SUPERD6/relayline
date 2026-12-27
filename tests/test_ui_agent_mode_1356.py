"""#1356: the ordinary page is frozen, the opt-in page uses the same two-click actions."""
import json
import os
import re
import threading
from unittest import mock

import pytest

from ccx import cli, config, holds, onlyperson, queue, settings, ui, workspace
from test_ccx import Env
from test_ui import EVIL, get, put_run
from test_ui_conv import machine_six
from test_ui_runs import HeadlessBrowser, request


# Served unchanged while the switch is off: compared with the checkout's own bytes, whatever its line endings.
CLASSIC = {"/": "index.html", "/index.html": "index.html", "/strings.json": "strings.json",
           "/app.js": "app.js", "/app.css": "app.css"}


def agent_words():
    return json.loads(ui._agent_strings())


@pytest.fixture
def server():
    srv = ui.UI(config.paths(), parse=cli.parse)
    thread = threading.Thread(target=srv.serve, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.stop()
        thread.join(5)


def test_off_serves_the_checkout_bytes(server):
    for route, name in CLASSIC.items():
        status, _, body = get(server, route)
        assert status == 200
        assert body.encode("utf-8") == (ui.STATIC / name).read_bytes(), route


def test_data_is_the_same_on_and_off(server, monkeypatch):
    # Empty hub. Freeze the clock, timezone-dependent totals and machine-specific readers.
    monkeypatch.setattr(ui, "today_view", lambda *args: {})
    monkeypatch.setattr(ui, "quota_view", lambda *args: [])
    monkeypatch.setattr(ui, "month_view", lambda *args: None)
    monkeypatch.setattr(ui, "measured_ref", lambda *args: None)
    monkeypatch.setattr(ui, "start_hint", lambda: {})
    bodies = []
    for value in ("off", "on"):
        settings.set_setting(server.p, "ui.agent_friendly", value)
        with mock.patch.object(ui, "time", wraps=ui.time) as clock:
            clock.time.return_value = 1750000000
            status, _, body = get(server, "/api/data", server.token)
        assert status == 200
        bodies.append(body)
    assert bodies[0] == bodies[1]


def test_broken_config_keeps_the_ordinary_page(server):
    server.p.settings.parent.mkdir(parents=True, exist_ok=True)
    server.p.settings.write_text("[ui\nagent_friendly = = on\n", encoding="utf-8")
    for route, name in CLASSIC.items():
        status, _, body = get(server, route)
        assert status == 200 and body.encode("utf-8") == (ui.STATIC / name).read_bytes(), route
    assert request(server, "/api/agent-friendly")[1] == {"enabled": False, "lang": None}
    assert "/agent.js" in request(server, "/settings")[1]


@pytest.mark.parametrize("text", ['ui = "x"\n', 'ui = 3\n'])
def test_ui_value_that_is_not_a_table_counts_as_off(server, text):
    server.p.settings.parent.mkdir(parents=True, exist_ok=True)
    server.p.settings.write_text(text, encoding="utf-8")
    for route, name in CLASSIC.items():
        status, _, body = get(server, route)
        assert status == 200 and body.encode("utf-8") == (ui.STATIC / name).read_bytes(), route


def test_settings_read_does_not_wait_for_the_data_lock(server):
    with server.lock:                       # /api/data holds it while it collects
        assert server.agent_settings() == {"enabled": False, "lang": None}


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
    settings.set_setting(server.p, "ui.lang", "zh")
    for enabled in (True, False):
        if enabled:
            assert request(server, path, {"enabled": True}) == (200, {"enabled": True})
        else:   # #1358: the page turns the mode on, only a terminal turns it off
            assert request(server, path, {"enabled": False})[0] == 403
            settings.set_setting(server.p, "ui.agent_friendly", "off")
        assert request(server, path)[1] == {"enabled": enabled, "lang": "zh"}
        assert "af_codex" not in request(server, "/strings.json")[1]["zh"]
        assert "af_codex" in request(server, "/agent-strings.json")[1]["zh"]
        for route in ("/", "/index.html"):
            html = request(server, route)[1]
            assert ("/agent.js" in html) is enabled
            assert ("/app.js" in html) is not enabled
        assert request(server, "/api/data")[1]["lang"] == "zh"


def test_every_key_in_both_languages():
    words = agent_words()
    own = json.loads(ui._static("agent-strings.json"))
    classic = json.loads(ui._static("strings.json"))
    assert words["zh"].keys() == words["en"].keys()
    assert own["zh"].keys() == own["en"].keys()
    for lang in ("zh", "en"):
        assert all(k.startswith("af_") for k in own[lang])
        assert not own[lang].keys() & classic[lang].keys()
        assert words[lang] == {**classic[lang], **own[lang]}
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


def test_parts_are_separate():
    """Without a browser: the refresh button is in the page itself, and each part catches its own failure."""
    # A Windows checkout may have CRLF line ends (no eol rule for ui_static); the patterns below assume LF.
    html = ui._static("agent.html").decode().replace("\r\n", "\n")
    js = ui._static("agent.js").decode().replace("\r\n", "\n")
    panel = re.search(r'<section id="progress-panel">(.*?)</section>', html, re.S).group(1)
    assert re.search(r'<button type="button" id="refresh" data-word="af_refresh">[^<]+</button>', panel)
    assert panel.index('id="refresh"') < panel.index('<div id="progress"></div>')
    for name, part in (("Decisions", "decisions"), ("Tasks", "tasks"), ("Progress", "progress"),
                       ("Reviews", "reviews"), ("Budget", "budget")):
        body = re.search(r"function render%s\(data\) \{\n(.*?)\n  \}\n" % name, js, re.S).group(1)
        assert body.lstrip().startswith(f'const box = $("{part}");\n    try {{'), name
        assert "catch (_) { unavailable(box); }" in body, name
    words_load = js[:js.index("words_();\n  bind(")]
    assert 'fetch("/agent-strings.json"' in words_load and "This page's text could not be loaded" in words_load


# Opt-in like the other browser smokes (tests/test_ui_runs.py); CI runs them in the ui-browser job.


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_buttons_and_receipts_in_browser(server, tmp_path, lang, monkeypatch):
    # Simulate PR 4 with a working person check. The terminal-only switch remains enforced.
    monkeypatch.setattr(ui.personcheck, "status", lambda: {"available": True, "why": None})
    monkeypatch.setattr(ui.UI, "_person_gate", lambda *args, **kwargs: True)
    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)
    for rid in ("one", "two"):
        put_run(server.p.hub, rid, root, brief=EVIL, review={"verdict": "pass", "by": "claude"})
    queue.add(root, "Queue", "task")
    queue.set_budget(root, 10)
    queue.update(root, "q1", cost_usd=2)
    machine_six(root)
    settings.set_setting(server.p, "ui.lang", lang)
    settings.set_setting(server.p, "ui.agent_friendly", "on")
    table = agent_words()[lang]
    # Use the real HTTP handlers and previews, stopping at the process boundary.
    launched = []

    def fake_chat(p, argv, cwd):
        launched.append((argv, cwd))
        return {"ok": True, "started": True, "run_id": "demo-123", "action": "demo-123"}

    monkeypatch.setattr(ui, "execute_chat", fake_chat)
    monkeypatch.setattr(ui, "execute", lambda *a, **kw: {"ok": True, "exit": 0})
    other = lambda raw: table["af_err_other"].replace("{raw}", raw)
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": server.url})
        browser.wait_for("!!document.querySelector('#progress p') && !!document.querySelector('#tasks button')")
        evaluate = browser.evaluate
        assert evaluate("document.documentElement.lang") == lang
        assert table["rv_pass"] in evaluate("reviews.innerText")
        assert "$8.00" in evaluate("budget.innerText")
        assert EVIL in evaluate("tasks.innerText")
        assert evaluate("document.querySelector('img,script:not([src])') === null")
        # One server failure per button, including each dynamically created confirmation.
        click_tools = """window.actual = fetch;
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
            }; true"""
        evaluate(click_tools)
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
                assert final == table["af_failed"].replace("{reason}", other("refused"))
            elif label == table["af_disable"]:
                assert table["af_off_terminal"] in final
                assert "ccx config set ui.agent_friendly off" in final
                assert server.agent_settings()["enabled"] is True
            else:
                assert final.startswith(tuple(table[k].split("{")[0] for k in ("af_done", "af_started"))), final
            assert evaluate("receipt.textContent") == final
            return final

        initial = labels()
        assert table["af_codex"] in initial and len(initial) >= 10
        # Each preview button names what it acts on: a run ID or the queue task's title.
        pattern = re.escape(table["af_check"]).replace(r"\{n\}", r"\d+").replace(r"\{action\}", ".+")
        named = [re.fullmatch(pattern.replace(r"\{what\}", "(.+)"), label) for label in initial]
        assert {"one", "two", "Queue"} <= {m.group(1) for m in named if m}
        confirmations = set()
        for label in initial:
            click(label, True)
            click(label, False)
            if label in (table["af_refresh"], table["af_disable"]):
                continue
            confirm, = set(labels()) - set(initial)
            confirmations.add(confirm)
            command = evaluate("preview.querySelector('pre').textContent")
            click(confirm, True)
            # Confirming keeps the checked command on screen, whatever the outcome.
            assert evaluate("preview.querySelector('pre').textContent") == command
            click(label, False)
            result = click(confirm, False)
            assert evaluate("preview.querySelector('pre').textContent") == command
            if label == table["af_codex"]:
                assert "demo-123" in result
                argv, cwd = launched[-1]
                assert workspace.canonical(cwd) == workspace.canonical(root)
                assert argv[-1] == draft and argv[argv.index("--to") + 1] == "codex"
                assert argv[argv.index("--mode") + 1] == "read"
        assert confirmations == {table[k] for k in ("af_confirm", "af_spend", "af_send")}
        # A confirmation is bound to the draft, and an HTTP 200 alone is not a success.
        click(table["af_codex"], False)
        evaluate("draft.value = 'Changed'; draft.dispatchEvent(new Event('input', {bubbles:true}))")
        assert not evaluate("!!document.querySelector('#preview button')")
        monkeypatch.setattr(ui, "execute_chat", lambda *a: {"ok": False, "error": EVIL})
        click(table["af_codex"], False)
        error = evaluate(f"clickButton({json.dumps(table['af_spend'])}, false)")[1]
        assert error == table["af_failed"].replace("{reason}", other(EVIL))
        assert evaluate("document.querySelector('img,script:not([src])') === null")
        server.demo = True
        demo = click(table["af_codex"], False)
        assert table["af_demo"] in demo and table["af_spend"] not in labels()
        # Once switched off outside the page, /settings can still enable the mode.
        settings.set_setting(server.p, "ui.agent_friendly", "off")
        browser.call("Page.navigate", {"url": server.url.replace("/#", "/settings#")})
        browser.wait_for("location.pathname === '/settings' && !!document.querySelector('#mode button')")
        evaluate(click_tools)
        click(table["af_enable"], True)
        click(table["af_enable"], False)
        assert server.agent_settings()["enabled"] is True
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_one_broken_part_in_browser(server, tmp_path, lang, monkeypatch):
    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)
    put_run(server.p.hub, "one", root, review={"verdict": "pass", "by": "claude"})
    queue.add(root, "Queue", "task")
    queue.set_budget(root, 10)
    settings.set_setting(server.p, "ui.lang", lang)
    settings.set_setting(server.p, "ui.agent_friendly", "on")
    table = agent_words()[lang]
    parts = ("decisions", "tasks", "reviews", "budget", "progress")
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": server.url})
        browser.wait_for("!!document.querySelector('#tasks article')")
        evaluate = browser.evaluate
        texts = lambda: evaluate("[%s].map(id => document.getElementById(id).innerText)" % ",".join(map(repr, parts)))
        before = dict(zip(parts, texts()))
        assert table["af_unavailable"] not in "".join(before.values())
        # Change the data on its way into the page, then use the refresh button in the page.
        evaluate("""window.actual = fetch; window.spoil = null;
            window.fetch = async (url, opts) => {
              const res = await actual(url, opts);
              if (!url.endsWith('/api/data') || !window.spoil) return res;
              if (window.spoil === 'all') return new Response('{"error":"server"}', {status: 500});
              const data = await res.json();
              window.spoil(data);
              return new Response(JSON.stringify(data), {status: 200});
            };
            window.refreshed = async () => {
              refresh.click();
              while (refresh.disabled) await new Promise(resolve => setTimeout(resolve, 5));
              return true;
            }; true""")

        def after(spoil):
            evaluate(f"window.spoil = {spoil}; refreshed()")
            return dict(zip(parts, texts()))

        # Each spoilt list is read by one part only: that part says so, the others stay as they were.
        for spoil, broken in (("d => d.projects.forEach(p => p.tasks.forEach(t => { t.ctl = [null]; }))", "tasks"),
                              ("d => { d.running = null; }", "progress"),
                              ("d => { d.conversations = null; }", "decisions")):
            now = after(spoil)
            assert now[broken] == table["af_unavailable"], broken
            for part in parts:
                if part not in (broken, "progress"):     # progress carries the refresh time
                    assert now[part] == before[part], (broken, part)
            assert table["af_unavailable"] not in "".join(now[p] for p in parts if p != broken)
        # Tasks without their pieces: every part built from pieces says so instead of "nothing here"; the budget
        # and the new-task form, which do not read pieces, stay.
        now = after("d => d.projects.forEach(p => p.tasks.forEach(t => delete t.pieces))")
        for part in ("tasks", "decisions", "reviews", "progress"):
            assert now[part] == table["af_unavailable"], part
        assert now["budget"] == before["budget"] and "$10.00" in now["budget"]
        assert evaluate("!!document.querySelector('#compose textarea')")
        # The whole read fails: every part says so, and the refresh button still works.
        now = after("'all'")
        assert all(now[part] == table["af_unavailable"] for part in parts)
        assert evaluate("refresh.isConnected && !refresh.disabled")
        assert evaluate("refresh.innerText") == table["af_refresh"]
        now = after("null")
        for part in ("decisions", "tasks", "reviews", "budget"):
            assert now[part] == before[part], part
        # The page's words cannot be read: a sentence in both languages, and the button reloads.
        original = ui._agent_strings
        monkeypatch.setattr(ui, "_agent_strings", lambda: b"{")
        browser.call("Page.reload")
        browser.wait_for("receipt.textContent.includes('Please refresh')")
        assert "这一页的文字读不到" in evaluate("receipt.textContent")
        assert evaluate("refresh.innerText") == "刷新 · Refresh"
        monkeypatch.setattr(ui, "_agent_strings", original)   # not undo(): that would also drop the test hub
        evaluate("refresh.click(); true")
        browser.wait_for("!!document.querySelector('#tasks article')")
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_waits_and_what_is_left_are_told_in_a_browser(server, tmp_path, monkeypatch):
    """What waits for the person and is no run (#1198), and a budget of which something spent is not known (#1778)."""
    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)
    monkeypatch.setattr(ui, "scratch_roots", lambda p: [])
    put_run(server.p.hub, "one", root, verdict={"ok": True})
    queue.add(root, "Known", "task")
    queue.update(root, "q1", status="done", verdict=True, cost_usd=0.2)
    queue.set_budget(root, 5)
    settings.set_setting(server.p, "ui.lang", "en")
    settings.set_setting(server.p, "ui.agent_friendly", "on")
    table = agent_words()["en"]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")

    def shows(part):
        browser.evaluate("document.querySelector('#refresh').click(); true")
        return browser.evaluate(f"document.querySelector('#{part}').innerText")
    try:
        browser.call("Page.navigate", {"url": server.url})
        browser.wait_for("!!document.querySelector('#budget p')")
        assert table["af_clear"] in shows("decisions") and "$4.80" in shows("budget") and "at most" not in shows("budget")
        queue.add(root, "Not known", "task")
        queue.update(root, "q2", status="done", verdict=True, cost_unknown=1)
        f = server.p.state / "intake.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"issues": {"me/tasks#7": {"number": 7, "title": "Export", "url": "https://github.com/me/tasks/issues/7",
                                                           "status": "waiting", "question": "Which format?"}}}), encoding="utf-8")
        monkeypatch.setenv("CLAUDECODE", "1")                                  # what the person typed is not kept for them
        assert onlyperson.leave(server.p, "merge", root, ["q", "accept", "r1", "--into-protected"], ["r1"], ["the check failed"])
        holds.hold("git", root, look_at=root / ".git" / "config", names=["core.pager"], why="a run changed it", run_id="r1")
        browser.evaluate("document.querySelector('#refresh').click(); true")
        browser.wait_for("document.querySelector('#decisions').innerText.includes('Which format?')")
        said = browser.evaluate("document.querySelector('#decisions').innerText")
        assert table["ask_t_issue"] in said and "https://github.com/me/tasks/issues/7" in said and table["af_clear"] not in said
        assert table["ask_t_held"] in said and "--kind git --ok" in said and "{" not in said
        assert table["ask_against"].replace("{what}", "the check failed") in said
        assert "at most $4.80" in browser.evaluate("document.querySelector('#budget').innerText")
        f.write_text("{", encoding="utf-8")                                    # what waits is not known: not called nothing
        for h in holds.held_all(root):
            os.unlink(h["file"])
        browser.evaluate("document.querySelector('#refresh').click(); true")
        browser.wait_for("!document.querySelector('#decisions').innerText.includes('Which format?')")
        said = browser.evaluate("document.querySelector('#decisions').innerText")
        assert table["af_clear"] not in said and "could not be read" in said
    finally:
        browser.close()
