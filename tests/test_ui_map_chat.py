"""The map and task composer share one project. Real demo page, no agents (#2174)."""
import json
import os

import pytest

from ccx import demo, ledger, ui
from test_demo import built, server  # noqa: F401 - fixtures
from test_ui_runs import HeadlessBrowser

pytestmark = pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")


@pytest.fixture
def map_page(server, tmp_path, monkeypatch):  # noqa: F811
    srv, base, p = server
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
        browser.wait_for("!!document.querySelector('.mapproj .cur') && !!document.querySelector('#chat-input')")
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
