"""Read-only panels (#1423) and the UI's incremental Codex quota reader (#1421)."""
import builtins
import json
import os
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from ccx import config, quotaview, ui
from test_ui import get
from test_ui_runs import HeadlessBrowser

API = "/api/panel/quota"


@pytest.fixture
def server():
    srv = ui.UI(config.paths())
    thread = threading.Thread(target=srv.serve)
    thread.start()
    try:
        yield srv
    finally:
        srv.stop()
        thread.join()


def fetch(srv, path=API):
    code, _, raw = get(srv, path, srv.token)
    assert code == 200, (path, raw)
    return json.loads(raw)


def test_panel_routes(server):
    for token in (None, "incorrect"):
        assert get(server, API, token)[0] == 403
    assert get(server, API, server.token, host="other.invalid")[0] == 403
    assert get(server, API, server.token, method="POST")[0] == 404
    for path in ("/api/panel/shell", "/api/panel/other", API + "/more", "/panels/other.js",
                 "/panels/../app.js", "/panels/%2e%2e/app.js"):
        assert get(server, path, server.token)[0] == 404
    for name in ("shell", "quota"):
        path = f"/panels/{name}.js"
        for page in ("/", "/runs/a-run"):
            assert f'src="{path}"' in get(server, page)[2]
        status, headers, script = get(server, path)
        assert status == 200 and headers["Content-Type"].split(";")[0] == "text/javascript"
        assert script and headers["X-Content-Type-Options"] == "nosniff"
        assert get(server, path, host="other.invalid")[0] == 403
    result = fetch(server)
    assert result["panel"] == "quota" and result["schema"] == 1 and result["as_of"] > 0
    assert result["ok"] and not result["stale"] and result["state"] == "unknown"
    assert result["data"]["sources"] == {"codex": "empty", "claude": "empty"}


def test_panel_works_while_legacy_request_holds_lock_and_after_it_fails(server, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def fail(*args, **kwargs):
        entered.set()
        release.wait()
        raise RuntimeError("failed")

    monkeypatch.setattr(ui, "collect", fail)
    answers = []
    thread = threading.Thread(target=lambda: answers.append(get(server, "/api/data", server.token)[0]))
    thread.start()
    try:
        assert entered.wait(10)
        assert fetch(server)["ok"]
        assert get(server, "/api/alive", server.token, method="POST")[0] == 200
        assert server.last_beat
    finally:
        release.set()
        thread.join()
    assert answers == [500] and fetch(server)["ok"]


def test_config_fallback_and_repair_across_nested_reads(server):
    p = server.p
    p.state.mkdir(exist_ok=True)
    p.settings.write_text("[broken", encoding="utf-8")
    assert get(server, "/")[0] == 200
    assert fetch(server)["config_stale"] is True
    data = fetch(server, "/api/data")
    assert set(data) == set("v generated lang poll_s beat_s demo billing start projects running quota leads agents "
                            "maps measured_ref asks discussions conversations track track_min suggestions suggestions_total "
                            "others others_total month inbox today week unreadable_lines".split())
    assert set(fetch(server, "/api/quota")) == {"quota"}
    p.settings.write_text('[ui]\nlang="zh"\n[billing]\nmode="subscription"', encoding="utf-8")
    assert fetch(server, "/api/data")["lang"] == "zh"
    assert not fetch(server).get("config_stale")
    p.settings.write_bytes(b"\xff")
    result = fetch(server)
    assert result["ok"] and result["config_stale"] is True
    data = fetch(server, "/api/data")
    assert data["lang"] == "zh" and data["billing"]["mode"] == "subscription"
    with pytest.raises(ValueError):  # commands outside display reads must still fail closed
        config.load_config(p)


def test_a_broken_configuration_still_stops_buttons_and_export(server, tmp_path):
    """The page may be drawn from the last readable settings; nothing that runs or writes may."""
    p = server.p
    assert fetch(server, "/api/data")
    p.state.mkdir(exist_ok=True)
    p.settings.write_text("[broken", encoding="utf-8")
    assert fetch(server, "/api/data") and fetch(server, "/api/quota")
    with pytest.raises(tomllib.TOMLDecodeError):    # LookupError would mean it went on and looked for the button
        server.find_button({"project": "any", "task": "_lead", "btn": "c0"})
    with pytest.raises(tomllib.TOMLDecodeError):
        server.conv_root("p" + "0" * 10)
    with pytest.raises(tomllib.TOMLDecodeError):
        ui.export(p, tmp_path / "page.html")
    assert not (tmp_path / "page.html").exists()


def rollout():
    d = config.codex_home() / "sessions" / time.strftime("%Y/%m/%d")
    d.mkdir(parents=True, exist_ok=True)
    return d / "rollout-one.jsonl"


def line(used, window="primary"):
    return json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "payload": {
        "type": "token_count", "rate_limits": {window: {"used_percent": used, "window_minutes": 300}}}}) + "\n"


def test_bad_samples_count_once_keep_good_windows_and_recover(server):
    f = rollout()
    bad = ('["rate_limits"]\n{"payload":["rate_limits"]}\n{"rate_limits":\n'
           '{"payload":{"type":"token_count","rate_limits":"bad"}}\n' + line("broken") + line(True))
    f.write_bytes((line(12) + bad + line(53, "secondary")).encode() + b'{"rate_limits":"\xff"}\n')
    assert [r["used"] for r in quotaview._codex_rates(ui.Reader(server.p))] == [0.12, 0.53]
    for _ in range(2):
        result = fetch(server)
        assert result["state"] == "ok" and result["data"]["sources"]["codex"] == "ok"
        rows = [r for r in result["data"]["rows"] if r["vendor"] == "codex"]
        assert [(r["window"], r["used"], r["skipped"]) for r in rows] == [
            ("primary", 0.12, 7), ("secondary", 0.53, 7)]
        assert all(r["read_at"] > 0 and r["resets_at"] is None and r["minutes"] == 300 for r in rows)
    f.write_text(line(70), encoding="utf-8")
    row = next(r for r in fetch(server)["data"]["rows"] if r["vendor"] == "codex")
    assert row["skipped"] == 0 and row["used"] == 0.7
    assert not (server.p.state / "codex-quota-cache.json").exists()


def test_an_overdrawn_plan_and_a_window_of_another_name_are_readings(server):
    rollout().write_text(line(130) + line(-5), encoding="utf-8")
    server.p.state.mkdir(exist_ok=True)
    (server.p.state / "quota.jsonl").write_text("".join(json.dumps({"ts": time.time(), "window": w, "used": u}) + "\n"
        for w, u in (("seven_day_other", 0.5), ("five_hour", 1.2), ("seven_day", -1))), encoding="utf-8")
    data = fetch(server)["data"]
    assert {(r["vendor"], r["window"], r["used"], r["skipped"]) for r in data["rows"]} == {
        ("codex", "primary", 1.3, 1), ("claude", "seven_day_other", 0.5, 1), ("claude", "five_hour", 1.2, 1)}
    assert [r["used"] for r in quotaview._codex_rates(ui.Reader(server.p))] == [1.3]      # the old view says the same


def test_panel_window_identifiers_cannot_expose_paths(server):
    names = ["seven_day_extra-2", "constructor", "a" * 64, "/fake/tom/config.json", r"D:\secret\file", "a" * 65]
    server.p.state.mkdir(exist_ok=True)
    (server.p.state / "quota.jsonl").write_text("".join(
        json.dumps({"ts": time.time(), "window": w, "used": i / 10}) + "\n" for i, w in enumerate(names)),
        encoding="utf-8")
    result = fetch(server)
    assert result["ok"] and "secret" not in json.dumps(result) and "fake" not in json.dumps(result)
    windows = {r["used"]: r["window"] for r in result["data"]["rows"] if r["vendor"] == "claude"}
    assert windows == {i / 10: w if i < 3 else None for i, w in enumerate(names)}


@pytest.mark.parametrize("source", ["codex", "claude"])
def test_non_finite_minutes_do_not_break_the_legacy_api_or_export(server, tmp_path, source):
    if source == "codex":
        rollout().write_text(line(42).replace('"window_minutes": 300', '"window_minutes": 1e309'), encoding="utf-8")
    else:
        server.p.state.mkdir(exist_ok=True)
        (server.p.state / "quota.jsonl").write_text(
            '{"ts": %s, "window":"five_hour", "used":0.42, "window_minutes":1e309}\n' % time.time(), encoding="utf-8")
    assert any(r["used"] == 0.42 and r["minutes"] is None for r in fetch(server)["data"]["rows"])
    snapshot = ui.export(server.p, tmp_path / "snapshot.html").read_text(encoding="utf-8")
    raw = snapshot.split('id="ccx-snapshot">', 1)[1].split("</script>", 1)[0]
    payloads = [raw]
    for path in ("/api/quota", "/api/data"):
        for _ in range(100):
            raw = get(server, path, server.token)[2]
            if any(r["used"] == 0.42 for r in json.loads(raw)["quota"]):
                break
            time.sleep(0.01)
        payloads.append(raw)
    for raw in payloads:
        rows = json.loads(raw, parse_constant=lambda token: pytest.fail(token))["quota"]
        assert any(r["agent"] == source and r["used"] == 0.42 and r["minutes"] is None for r in rows)


def test_expired_quota_files_release_only_their_own_cursors():
    reader = ui.Reader(config.paths())
    f = rollout()
    f.write_text(line(42), encoding="utf-8")
    assert quotaview._codex_rates(reader)
    reader.lines(f, lambda n, _: n + 1, 0)
    assert len(reader._tail) == 2
    old = time.time() - 10 * 86400
    os.utime(f, (old, old))
    assert quotaview._codex_rates(reader) == []
    assert list(reader._tail) == [(f, "<lambda>")]


def test_config_fallback_is_bound_to_the_read_that_used_it(monkeypatch):
    from ccx import console
    ctx = console.Context(config.paths())
    ctx.p.state.mkdir(exist_ok=True)
    ctx.p.settings.write_text("[broken", encoding="utf-8")
    entered, release = threading.Event(), threading.Event()

    def hold(c):
        entered.set()
        release.wait(10)
        return {}

    monkeypatch.setitem(console.REGISTRY, "blocked", SimpleNamespace(schema=1, collect=hold, state=lambda _: "ok"))
    try:
        console.run_panel("blocked", ctx, timeout=0)
        assert entered.wait(10)
        ctx.p.settings.write_text("", encoding="utf-8")
        assert not console.run_panel("quota", ctx)["config_stale"]
    finally:
        release.set()
    slot = ctx.slots["blocked", None, 7]
    assert slot.done.wait(10) and slot.last["config_stale"]


def test_lines_added_half_written_or_rewritten_count_once(server):
    def seen():
        row = next(r for r in fetch(server)["data"]["rows"] if r["vendor"] == "codex")
        return row["used"], row["skipped"]
    f = rollout()
    f.write_bytes((line(10) + line("broken")).encode())
    assert seen() == (0.1, 1)
    whole = line(20).encode()
    with f.open("ab") as out:
        out.write(whole[:60])
    assert seen() == (0.1, 1)                       # half a line is not a damaged one
    with f.open("ab") as out:
        out.write(whole[60:] + line("broken").encode())
    assert seen() == (0.2, 2)
    f.write_bytes(f.read_bytes().replace(b'"used_percent": 20', b'"used_percent": 90'))
    later = time.time() + 5
    os.utime(f, (later, later))                     # the same size: on a coarse clock only this tells them apart
    assert seen() == (0.9, 2)


def test_a_session_archived_during_the_scan_is_not_unreadable(server, monkeypatch):
    f = rollout()
    f.write_text(line(10), encoding="utf-8")
    f.with_name("rollout-two.jsonl").write_text(line(11), encoding="utf-8")
    real = ui.Reader.lines

    def lines(self, path, *args, **kwargs):
        if path == f:
            raise FileNotFoundError
        return real(self, path, *args, **kwargs)

    monkeypatch.setattr(ui.Reader, "lines", lines)
    data = fetch(server)["data"]
    assert data["sources"]["codex"] == "ok" and [r["used"] for r in data["rows"] if r["vendor"] == "codex"] == [0.11]


def test_unreadable_is_not_empty_and_partial_keeps_readings(server, monkeypatch):
    f = rollout()
    f.write_text(line(10), encoding="utf-8")
    real_open = builtins.open

    def locked(path, *args, **kwargs):
        if path == f:
            raise PermissionError("private/path")
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(builtins, "open", locked)
        old = next(r for r in ui.quota_view(ui.Reader(server.p)) if r["agent"] == "codex")
        assert old["read_error"] and not old["unknown"]
        result = fetch(server)
        assert result["state"] == "read_error" and result["why_code"] == "read_error"
        assert result["data"]["sources"]["codex"] == "unreadable"
        assert "private" not in json.dumps(result)
        f.with_name("rollout-other.jsonl").write_text(line(44), encoding="utf-8")
        data = fetch(server)["data"]
        assert data["sources"]["codex"] == "partial"
        assert any(r["used"] == 0.44 for r in data["rows"])
    assert fetch(server)["data"]["sources"]["codex"] == "ok"


def test_one_unreadable_vendor_does_not_freeze_the_other(server):
    f, claude = rollout(), server.p.state / "quota.jsonl"
    f.write_text(line(10), encoding="utf-8")
    claude.parent.mkdir(exist_ok=True)
    claude.write_text(json.dumps({"ts": time.time(), "window": "five_hour", "used": 0.5}) + "\n", encoding="utf-8")
    assert fetch(server)["data"]["sources"] == {"codex": "ok", "claude": "ok"}
    claude.unlink()
    claude.mkdir()
    f.write_text(line(80), encoding="utf-8")
    result = fetch(server)
    assert result["ok"] and not result["stale"] and result["data"]["sources"]["claude"] == "unreadable"
    assert [r["used"] for r in result["data"]["rows"] if r["vendor"] == "codex"] == [0.8]
    f.unlink()
    f.mkdir()
    result = fetch(server)                      # nothing can be read: the last numbers stay, marked old
    assert not result["ok"] and result["stale"] and result["data"]["sources"]["codex"] == "unreadable"
    assert [r["used"] for r in result["data"]["rows"] if r["vendor"] == "codex"] == [0.8]


def test_unreadable_after_empty_does_not_keep_reporting_empty(server):
    assert fetch(server)["state"] == "unknown"
    (server.p.state / "quota.jsonl").mkdir(parents=True)
    failed = fetch(server)
    assert not failed["ok"] and failed["data"]["sources"]["claude"] == "unreadable"


def test_no_config_or_bad_collector_shape_cannot_leak_to_response(server, monkeypatch):
    from ccx import console
    with monkeypatch.context() as m:
        m.setattr(config, "load_config", mock.Mock(side_effect=OSError("/private/name")))
        result = fetch(server)
        assert not result["ok"] and result["why_code"] == "config"
        assert result["config_stale"] and "private" not in json.dumps(result)
    with monkeypatch.context() as m:
        m.setattr(console.REGISTRY["quota"], "collect", lambda ctx: None)
        assert fetch(server)["why_code"] == "bad_shape"
    assert fetch(server)["ok"]


def test_folder_failure_and_bad_claude_record(server, monkeypatch):
    f = rollout()
    scan = os.scandir

    def locked(path):
        if Path(path) == f.parent:
            raise PermissionError
        return scan(path)

    server.p.state.mkdir(exist_ok=True)
    (server.p.state / "quota.jsonl").write_text("[]\n" + json.dumps({
        "ts": time.time(), "window": "five_hour", "used": 0.5}) + "\n", encoding="utf-8")
    monkeypatch.setattr(os, "scandir", locked)
    result = fetch(server)
    assert result["data"]["sources"] == {"codex": "unreadable", "claude": "ok"}
    assert any(row["used"] == 0.5 and row["skipped"] == 1 for row in result["data"]["rows"])


def test_wrong_shape_exception_and_placeholders_never_replace_good_data(server, monkeypatch):
    rollout().write_text(line(40), encoding="utf-8")
    good = fetch(server)
    assert good["state"] == "ok"
    with monkeypatch.context() as m:
        read = mock.Mock()
        m.setattr(quotaview, "quota_view", read)
        for value, why in (([{"agent": "codex"}], "bad_shape"),
                           ([{"agent": "codex", "read_error": "/private/name"}], "read_error"),
                           (OSError("/private/name"), "read_error")):
            read.side_effect = [value]
            failed = fetch(server)
            assert not failed["ok"] and failed["why_code"] == why and failed["stale"]
            assert failed["data"] == good["data"] and failed["as_of"] == good["as_of"]
            assert "private" not in json.dumps(failed)
    assert not fetch(server)["stale"]


def test_slow_panel_is_single_flight_and_late_answers_stay_in_their_query(monkeypatch, tmp_path):
    from ccx import console
    ctx = console.Context(config.paths(), tmp_path, 7)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow(c):
        calls.append(c.days)
        if c.days == 7:
            entered.set()
            release.wait()
        return {"days": c.days}

    fake = SimpleNamespace(schema=1, collect=slow, state=lambda data: "ok")
    monkeypatch.setitem(console.REGISTRY, "fixture", fake)
    try:
        first = console.run_panel("fixture", ctx, timeout=0)
        assert first["state"] == "loading" and first["why_code"] == "timeout" and not first["data"]
        assert entered.wait(10)
        second = console.run_panel("fixture", ctx, timeout=0)
        assert second == first and calls == [7]
        assert console.run_panel("quota", ctx)["ok"]
        other = replace(ctx, days=1)
        assert console.run_panel("fixture", other)["data"] == {"days": 1}
    finally:
        release.set()
    assert ctx.slots["fixture", tmp_path, 7].done.wait(10)
    release.clear()
    try:
        stuck = console.run_panel("fixture", ctx, timeout=0)
        assert stuck["stale"] and stuck["data"] == {"days": 7} and stuck["why_code"] == "timeout"
    finally:
        release.set()
    assert ctx.slots["fixture", tmp_path, 7].done.wait(10)
    fake.collect = mock.Mock(side_effect=OSError())
    for query in (ctx, other):
        stale = console.run_panel("fixture", query)
        assert stale["stale"] and stale["data"] == {"days": query.days}
    assert not console.run_panel("fixture", replace(ctx, project=None))["data"]


def test_two_tabs_share_one_read_and_both_get_its_answer(monkeypatch):
    from ccx import console
    ctx = console.Context(config.paths())
    entered, release, calls, answers = threading.Event(), threading.Event(), [], []

    def slow(c):
        calls.append(1)
        entered.set()
        release.wait()
        return {"n": len(calls)}

    monkeypatch.setitem(console.REGISTRY, "fixture", SimpleNamespace(schema=1, collect=slow, state=lambda d: "ok"))
    tabs = [threading.Thread(target=lambda: answers.append(console.run_panel("fixture", ctx, timeout=30)))
            for _ in range(2)]
    tabs[0].start()
    assert entered.wait(10)
    tabs[1].start()
    time.sleep(0.2)                                 # the second one is waiting by now, or will find it done
    release.set()
    for tab in tabs:
        tab.join(30)
    assert [a["ok"] for a in answers] == [True, True] and answers[0]["data"]["n"] == 1


def test_a_poll_on_a_stuck_read_waits_only_what_is_left(monkeypatch):
    from ccx import console
    ctx, release = console.Context(config.paths()), threading.Event()
    monkeypatch.setitem(console.REGISTRY, "fixture",
                        SimpleNamespace(schema=1, collect=lambda c: release.wait(), state=lambda d: "ok"))
    try:
        console.run_panel("fixture", ctx, timeout=0)
        ctx.slots["fixture", None, 7].started -= 60
        before = time.monotonic()
        assert console.run_panel("fixture", ctx, timeout=30)["why_code"] == "timeout"
        assert time.monotonic() - before < 15
    finally:
        release.set()


def test_hung_panel_cannot_keep_process_alive(tmp_path):
    script = tmp_path / "hang.py"
    script.write_text(
        "import threading\nfrom ccx import config, console\n"
        "entered = threading.Event()\n"
        "def hang(ctx):\n    entered.set()\n    threading.Event().wait()\n"
        "console.REGISTRY['quota'].collect = hang\n"
        "console.run_panel('quota', console.Context(config.paths()), timeout=0)\n"
        "assert entered.wait(10)\n", encoding="utf-8")
    subprocess.run([sys.executable, str(script)], cwd=tmp_path, check=True, timeout=30,
                   env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})


def test_export_leaves_no_panel_scripts_or_dependencies(tmp_path):
    out = ui.export(config.paths(), tmp_path / "out" / "page.html")
    page = out.read_text(encoding="utf-8")
    assert "/panels/" not in page and "/api/panel/" not in page
    assert "CCX.panels.register(" not in page and "ccx-snapshot" in page
    assert list(out.parent.iterdir()) == [out]


@pytest.mark.CCX_UI_BROWSER(reason="open the exported file with networking blocked")
def test_export_browser_never_requests_a_script_or_api(tmp_path):
    out = ui.export(config.paths(), tmp_path / "snapshot.html")
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.enable")
        browser.call("Page.addScriptToEvaluateOnNewDocument", {"source": """
            window.attempts = [];
            window.fetch = url => { attempts.push(String(url)); return Promise.reject(Error('offline')); };
            XMLHttpRequest.prototype.open = (_, url) => attempts.push(String(url));
            navigator.sendBeacon = url => attempts.push(String(url));
        """})
        browser.call("Page.navigate", {"url": out.as_uri()})
        browser.wait_for("document.getElementById('ccx-snapshot') && document.readyState === 'complete'")
        assert browser.evaluate("Array.from(document.scripts, s => s.src).filter(Boolean)") == []
        said = "document.getElementById('panels').textContent"
        one = browser.evaluate(said)
        browser.evaluate("document.querySelector('[data-do=lang]').click()")
        assert one and browser.evaluate(said) not in ("", one)        # the note follows the language
        assert browser.evaluate("attempts.concat(performance.getEntriesByType('resource').map(r => r.name))") == []
    finally:
        browser.close()
