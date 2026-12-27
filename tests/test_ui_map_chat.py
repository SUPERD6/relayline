"""The map and task composer share one project. Real demo page, no agents (#2174)."""
import json
import os

import pytest

from ccx import demo, ledger, ui
from test_demo import built, server  # noqa: F401 - fixtures
from test_ui_runs import HeadlessBrowser

pytestmark = pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")


@pytest.fixture
def map_page(server, tmp_path, monkeypatch, request):  # noqa: F811
    srv, base, p = server
    if getattr(request, "param", None) == "shop-only":
        # collect() can still list a project when building its map failed.
        project_map = ui.project_map

        def shop_only(rd, paths, pr, *args, **kwargs):
            if pr["name"] != demo.SHOP:
                raise ValueError("missing map")
            return project_map(rd, paths, pr, *args, **kwargs)

        monkeypatch.setattr(ui, "project_map", shop_only)
    # The busiest project (shop-api) must not be the first option, even if timestamps tie.
    collect = ui.collect

    def docs_first(*args, **kwargs):
        data = collect(*args, **kwargs)
        data["projects"].sort(key=lambda pr: pr["name"] != demo.DOCS)
        return data

    monkeypatch.setattr(ui, "collect", docs_first)
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "map-browser")
    try:
        browser.call("Page.navigate", {"url": srv.url})
        browser.wait_for("!!document.querySelector('#main .map') && !!document.querySelector('#chat-input')")
        assert browser.evaluate("!!document.querySelector('.mapproj .cur')")
        browser.evaluate("""window.chip = name => [...document.querySelectorAll('.mapproj a')].find(a => a.textContent === name);
            window.draft = text => {
              const box = document.querySelector('#chat-input');
              box.value = text;
              box.dispatchEvent(new Event('input', {bubbles:true}));
              document.querySelector('[data-chat=preview]').click();
            }""")
        yield browser, srv, base / "projects"
        assert not any(r.get("type") == "ui_command" for r in ledger.rows(p))
    finally:
        browser.close()


@pytest.mark.parametrize("map_page", ["shop-only"], indirect=True)
def test_missing_map_keeps_the_selected_project_on_redraw(map_page):
    b, srv, projects = map_page
    assert "shop-api" in b.evaluate("document.querySelector('#main h1').textContent")
    b.evaluate("""const select = document.querySelector('#chat-project');
        select.selectedIndex = 0;
        select.dispatchEvent(new Event('change', {bubbles:true}));""")
    b.evaluate("draft('Read docs')")
    b.wait_for("!!document.querySelector('[data-chat=confirm]')")
    assert next(reversed(srv.chats.values()))["root"] == projects / demo.DOCS
    for redraw in (False, True):
        if redraw:
            b.evaluate("document.querySelector('[data-do=lang]').click()")
        assert "docs-site" in b.evaluate("document.querySelector('#main h1').textContent")
        assert not b.evaluate("!!document.querySelector('#main .map')")
        assert b.evaluate("chip('docs-site').matches('.cur')")
        note = b.evaluate("document.querySelector('#main > .lead[role=note]').textContent")
        assert "地图暂时无法显示" in note or "map is unavailable" in note
        assert b.evaluate("document.querySelector('#chat-project').selectedOptions[0].textContent") == "docs-site"
        assert "docs-site" in b.evaluate("document.querySelector('[data-chat=confirm]').textContent")
    b.evaluate("history.back()")
    b.wait_for("!!document.querySelector('#main .map')")
    assert b.evaluate("document.querySelector('#chat-project').selectedOptions[0].textContent") == "shop-api"
    assert not b.evaluate("!!document.querySelector('[data-chat=confirm]')")


@pytest.mark.parametrize("late", [False, True])
def test_back_to_same_map_discards_conversation_preview(map_page, late):
    b, _, projects = map_page
    pid = ui.project_key(projects / demo.SHOP)
    b.evaluate("draft('Read map')")
    b.wait_for("!!document.querySelector('[data-chat=confirm]')")
    b.evaluate(f"""document.querySelector('#nav a[href="#/conv/{pid}"]').click()""")
    b.wait_for("!!document.querySelector('.run-notices') && !document.querySelector('#main .map')")
    assert b.evaluate("document.querySelector('#chat-input').value") == "Read map"
    assert not b.evaluate("!!document.querySelector('[data-chat=confirm]')")
    if late:
        b.evaluate("""const real = window.fetch;
            window.fetch = async (url, opts) => {
              const response = await real(url, opts);
              if (url !== '/api/chat/prepare') return response;
              const data = await response.json();
              return new Promise(resolve => window.release = () => resolve({ok:true, json:async () => data}));
            }""")
    b.evaluate("draft('Read orders')")
    b.wait_for("!!window.release" if late else "!!document.querySelector('[data-chat=confirm]')")
    b.evaluate("history.back()")
    b.wait_for("!!document.querySelector('#main .map')")
    if late:
        b.evaluate("release(); new Promise(resolve => setTimeout(resolve, 0))")
    assert b.evaluate("document.querySelector('#chat-project').value") == pid
    assert b.evaluate("document.querySelector('#chat-input').value") == "Read orders"
    assert not b.evaluate("!!document.querySelector('.ui-chat .cmd, [data-chat=confirm]')")


def test_headless_map_project_and_drafts_follow_navigation(map_page):
    b, srv, projects = map_page
    state = """[document.querySelector('.mapproj .cur').textContent,
                document.querySelector('#chat-project').selectedOptions[0].textContent,
                document.querySelector('#chat-input').value, !!document.querySelector('.ui-chat .cmd, [data-chat=confirm]')]"""
    assert b.evaluate("document.querySelector('#chat-project').options[0].textContent") == "docs-site"
    assert b.evaluate(state) == ["shop-api", "shop-api", "", False]
    for name, task, other, saved in (("shop-api", "读订单", "docs-site", ""),
                                     ("docs-site", "读文档", "shop-api", "读订单")):
        b.evaluate(f"draft({json.dumps(task)})")
        b.wait_for("!!document.querySelector('[data-chat=confirm]')")
        assert name in b.evaluate("document.querySelector('[data-chat=confirm]').textContent")
        assert next(reversed(srv.chats.values()))["root"] == projects / name
        b.evaluate(f"chip('{other}').click()")
        b.wait_for(f"chip('{other}').matches('.cur')")
        assert b.evaluate(state) == [other, other, saved, False]
    b.evaluate("history.back()")
    b.wait_for("chip('docs-site').matches('.cur')")
    assert b.evaluate(state) == ["docs-site", "docs-site", "读文档", False]
    b.evaluate("history.back()")
    b.wait_for("chip('shop-api').matches('.cur')")
    assert b.evaluate(state) == ["shop-api", "shop-api", "读订单", False]
    b.evaluate("document.querySelector('[data-chat=preview]').click()")
    b.wait_for("!!document.querySelector('[data-chat=confirm]')")
    b.evaluate("""const select = document.querySelector('#chat-project');
        select.selectedIndex = 0;
        select.dispatchEvent(new Event('change', {bubbles:true}));""")
    b.wait_for("chip('docs-site').matches('.cur')")
    assert b.evaluate(state) == ["docs-site", "docs-site", "读文档", False]


def test_headless_map_late_preview_after_round_trip(map_page):
    b, _, _ = map_page
    b.evaluate("""const originalFetch = window.fetch;
        window.held = [];
        window.fetch = (url, opts) => url === '/api/chat/prepare' && held.length < 2 || url === '/api/chat/run'
          ? new Promise(resolve => held.push(status => resolve({status, ok:status === 200,
              json:async () => ({nonce:'old', cmd:'old command', error:'old error'})})))
          : originalFetch(url, opts);
        draft('first');""")
    b.wait_for("held.length === 1")
    b.evaluate("chip('docs-site').click()")
    b.wait_for("chip('docs-site').matches('.cur')")
    b.evaluate("draft('second')")
    b.wait_for("held.length === 2")
    b.evaluate("chip('shop-api').click()")
    b.wait_for("chip('shop-api').matches('.cur')")
    # Same text and project as the first request. Only the newest preview belongs here.
    b.evaluate("document.querySelector('[data-chat=preview]').click()")
    cmd = "document.querySelector('.ui-chat .cmd pre')?.textContent"
    b.wait_for(f"{cmd}?.includes('first')")
    fresh = b.evaluate(cmd)
    for index, status in enumerate((200, 500)):
        b.evaluate(f"held[{index}]({status}); new Promise(resolve => setTimeout(resolve, 0))")
        assert b.evaluate(cmd) == fresh
        assert b.evaluate("!!document.querySelector('[data-chat=confirm]') && !document.querySelector('.ui-chat [role=status]')")
    b.evaluate("document.querySelector('[data-chat=confirm]').click()")  # intercepted, never sent
    b.wait_for("held.length === 3")
    b.evaluate("chip('docs-site').click()")
    b.wait_for("chip('docs-site').matches('.cur')")
    b.evaluate("held[2](500); new Promise(resolve => setTimeout(resolve, 0))")
    assert not b.evaluate("!!document.querySelector('.ui-chat [role=status], .ui-chat .cmd')")
