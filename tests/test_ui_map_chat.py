"""The map and task composer share one project. Real demo page, no agents (#2174)."""
import json
import os

import pytest

from ccx import demo, ledger, ui
from test_demo import built, server  # noqa: F401 - fixtures
from test_ui_runs import HeadlessBrowser, daily_role

pytestmark = pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")


@pytest.fixture
def available_maps():
    return set()


@pytest.fixture
def map_page(server, tmp_path, monkeypatch, request, available_maps):  # noqa: F811
    srv, base, p = server
    scenario = getattr(request, "param", None)
    if scenario == "roles":
        for name in (demo.SHOP, demo.DOCS):
            daily_role(base / "projects" / name)
    if scenario in ("shop-only", "no-maps"):
        # collect() can still list a project when building its map failed.
        if scenario == "shop-only":
            available_maps.add(demo.SHOP)
        project_map = ui.project_map

        def partial(rd, paths, pr, *args, **kwargs):
            if pr["name"] not in available_maps:
                raise ValueError("missing map")
            return project_map(rd, paths, pr, *args, **kwargs)

        monkeypatch.setattr(ui, "project_map", partial)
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
        browser.wait_for("!!document.querySelector('#chat-input')")
        if scenario == "no-maps":
            assert browser.evaluate("!!document.querySelector('#main > .lead[role=note]') && !document.querySelector('#main .map')")
        else:
            assert browser.evaluate("!!document.querySelector('#main .map')")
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


def change(b, field, value):
    b.evaluate(f"""(() => {{
        const select = document.getElementById({json.dumps(field)});
        select.value = {json.dumps(value)};
        select.dispatchEvent(new Event('change', {{bubbles:true}}));
    }})()""")


@pytest.mark.parametrize("map_page", ["no-maps"], indirect=True)
def test_all_maps_missing_then_only_the_other_project_recovers(map_page, available_maps):
    b, srv, projects = map_page
    assert not b.evaluate("!!document.querySelector('#main .map')")
    assert b.evaluate("document.querySelector('#chat-project').selectedOptions[0].textContent") == demo.DOCS
    initial = b.evaluate("document.querySelector('#main h1').textContent")
    change(b, "chat-project", ui.project_key(projects / demo.SHOP))
    b.evaluate("draft('Check orders')")
    b.wait_for("!!document.querySelector('[data-chat=confirm]')")
    assert next(reversed(srv.chats.values()))["root"] == projects / demo.SHOP
    b.evaluate("window.heading = document.querySelector('#main h1')")
    available_maps.add(demo.DOCS)  # the next real poll can draw docs-site, but not shop-api
    b.wait_for("heading !== document.querySelector('#main h1')")
    assert b.evaluate("document.querySelector('#chat-project').selectedOptions[0].textContent") == demo.SHOP
    assert demo.DOCS in initial and demo.SHOP in b.evaluate("document.querySelector('#main h1').textContent")
    assert b.evaluate("chip('shop-api').matches('.cur') && !!document.querySelector('#main > .lead[role=note]')")
    assert demo.SHOP in b.evaluate("document.querySelector('[data-chat=confirm]').textContent")
    assert b.evaluate("document.querySelector('#chat-input').value") == "Check orders"
    b.evaluate("history.back()")
    b.wait_for("!!document.querySelector('#main .map') && chip('docs-site').matches('.cur')")
    assert not b.evaluate("!!document.querySelector('[data-chat=confirm]')")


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


@pytest.mark.parametrize("map_page", ["complete", "no-maps"], indirect=True)
@pytest.mark.parametrize("late", [False, True])
def test_back_to_same_map_discards_conversation_preview(map_page, late):
    b, _, projects = map_page
    pid = ui.project_key(projects / demo.SHOP)
    has_map = b.evaluate("!!document.querySelector('#main .map')")
    if not has_map:
        change(b, "chat-project", pid)
    if late:
        b.evaluate("""const real = window.fetch;
            window.fetch = async (url, opts) => {
              const response = await real(url, opts);
              if (url !== '/api/chat/prepare') return response;
              const data = await response.json();
              return new Promise(resolve => window.release = () => resolve({ok:true, json:async () => data}));
            }""")
    def cross(task, navigate, arrived):
        b.evaluate(f"draft({json.dumps(task)})")
        b.wait_for("!!window.release" if late else "!!document.querySelector('[data-chat=confirm]')")
        b.evaluate(navigate)
        b.wait_for(arrived)
        if late:
            b.evaluate("release(); delete window.release; new Promise(resolve => setTimeout(resolve, 0))")
        assert b.evaluate("document.querySelector('#chat-project').value") == pid
        assert b.evaluate("document.querySelector('#chat-input').value") == task
        assert not b.evaluate("!!document.querySelector('.ui-chat .cmd, [data-chat=confirm]')")

    cross("Read map", f"""document.querySelector('#nav a[href="#/conv/{pid}"]').click()""",
          "!!document.querySelector('.run-notices') && !document.querySelector('#main .map')")
    cross("Read orders", "history.back()", "!!document.querySelector('#main [data-map-project]')")
    assert b.evaluate("!!document.querySelector('#main .map')") == has_map


@pytest.mark.parametrize("map_page", ["roles"], indirect=True)
@pytest.mark.parametrize("task,chosen", [("Implement parser", "read"), ("Read parser", "write")])
def test_role_retarget_and_late_list_after_return(map_page, task, chosen):
    b, srv, projects = map_page
    shop, docs = projects / demo.SHOP, projects / demo.DOCS

    def check_preview(root, mode):
        b.wait_for(f"document.querySelector('#chat-mode')?.value === '{mode}'")
        job = next(reversed(srv.chats.values()))
        argv = job["argv"]
        assert job["root"] == root and argv[-1] == task
        assert argv[argv.index("--mode") + 1] == mode

    b.wait_for("!!document.querySelector('[data-chat-role=build]')")
    b.evaluate(f"""const box = document.querySelector('#chat-input');
        box.value = {json.dumps(task)};
        box.dispatchEvent(new Event('input', {{bubbles:true}}));
        document.querySelector('[data-chat-role=build]').click();
        document.querySelector('[data-chat=preview]').click()""")
    check_preview(shop, "write" if chosen == "read" else "read")
    change(b, "chat-mode", chosen)
    check_preview(shop, chosen)
    # Hold the first role list for docs-site until the second visit has loaded its own.
    b.evaluate("""const real = window.fetch;
        window.fetch = async (url, opts) => {
          if (!url.startsWith('/api/roles?')) return real(url, opts);
          window.fetch = real;
          const data = await (await real(url, opts)).json();
          data.roles[0].name = 'outdated';
          return new Promise(resolve => window.releaseRoles = ok => resolve({ok, json:async () => data}));
        }""")
    change(b, "chat-project", ui.project_key(docs))
    b.wait_for("!!window.releaseRoles")
    assert not b.evaluate("!!document.querySelector('[data-chat=confirm]')")
    b.evaluate("document.querySelector('[data-chat=preview]').click()")
    b.wait_for("!!document.querySelector('#chat-mode')")
    # A read restriction follows the task. Permission to write doesn't follow it to another project.
    assert b.evaluate("document.querySelector('#chat-mode').value") == "read"
    check_preview(docs, "read")
    change(b, "chat-mode", "write")
    check_preview(docs, "write")
    b.evaluate("chip('shop-api').click()")
    b.wait_for("chip('shop-api').matches('.cur')")
    b.evaluate("document.querySelector('[data-chat=preview]').click()")
    check_preview(shop, chosen)
    change(b, "chat-project", ui.project_key(docs))
    b.wait_for("!!document.querySelector('[data-chat-role=build]')")
    assert not b.evaluate("!!document.querySelector('[data-chat=confirm]')")
    b.evaluate("document.querySelector('[data-chat=preview]').click()")
    check_preview(docs, "write")
    notice = b.evaluate("document.querySelector('.ui-chat .cmd [role=note] strong').textContent")
    assert "允许写入" in notice or "allows writes" in notice
    b.evaluate(f"releaseRoles({json.dumps(chosen == 'read')}); new Promise(resolve => setTimeout(resolve, 0))")
    assert b.evaluate("[...document.querySelectorAll('[data-chat-role]')].map(el => el.dataset.chatRole)") == ["build"]
    check_preview(docs, "write")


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
    # A preview left behind is dropped. What was confirmed is answered for, under the name of its own project.
    said = b.evaluate("document.querySelector('.ui-chat [role=status]').textContent")
    assert "old error" in said and "shop-api" in said and fresh.strip().splitlines()[0] in said
    assert not b.evaluate("!!document.querySelector('.ui-chat .cmd')")


def test_a_refusal_that_comes_after_another_project_was_chosen_is_still_said(map_page):
    """The command starts at once, and why it was refused comes with a later read of its receipt."""
    b, _, _ = map_page
    b.evaluate("""const originalFetch = window.fetch, reply = d => Promise.resolve(new Response(JSON.stringify(d), {status: 200}));
        window.refused = false;
        window.fetch = (url, opts) => url === '/api/chat/run' ? reply({ok:true, started:true, pending:true, result_url:'/api/chat/result/one'})
          : url === '/api/chat/result/one' ? reply(refused ? {ok:false, pending:false, delegated:false, decision:'self', reason:'busy elsewhere'} : {ok:true, pending:true})
          : originalFetch(url, opts);
        draft('first');""")
    b.wait_for("!!document.querySelector('[data-chat=confirm]')")
    b.evaluate("document.querySelector('[data-chat=confirm]').click()")
    b.wait_for("!!document.querySelector('.ui-chat [role=status]')")
    b.evaluate("chip('docs-site').click()")
    b.wait_for("chip('docs-site').matches('.cur')")
    b.evaluate("refused = true")
    b.wait_for("document.querySelector('.ui-chat [role=status]')?.textContent.includes('busy elsewhere')")
    assert "shop-api" in b.evaluate("document.querySelector('.ui-chat [role=status]').textContent")


def test_a_link_that_comes_while_the_person_types_is_shown_after(map_page):
    """While nothing is new the box is not drawn again; what came in meanwhile is said once the person has left it."""
    b, _, _ = map_page
    b.evaluate("""const originalFetch = window.fetch, reply = d => Promise.resolve(new Response(JSON.stringify(d), {status: 200}));
        window.href = null; window.asked = 0;
        window.fetch = (url, opts) => url === '/api/chat/run' ? reply({ok:true, started:true, pending:true, href, result_url:'/api/chat/result/one'})
          : url === '/api/chat/result/one' ? (asked++, reply({ok:true, pending:true, href}))
          : url !== '/api/data' ? originalFetch(url, opts)
          : originalFetch(url, opts).then(async r => {      // its clock alone has the page drawn again every time (#2362)
              const d = await r.json(); d.today.until = 0; d.poll_s = 1; return new Response(JSON.stringify(d), {status: 200}); });
        draft('first');""")
    b.wait_for("!!document.querySelector('[data-chat=confirm]')")
    b.evaluate("document.querySelector('[data-chat=confirm]').click()")
    b.wait_for("!!document.querySelector('.ui-chat [role=status]') && asked > 0")
    b.evaluate("window.box = document.querySelector('.ui-chat'); window.before = asked")
    b.wait_for("asked >= before + 3")
    assert b.evaluate("document.querySelector('.ui-chat') === box")
    b.evaluate("document.getElementById('chat-input').focus(); href = '/runs/r-1'; before = asked")
    b.wait_for("asked >= before + 3")          # it was told of the link, and the next time it is nothing new
    assert b.evaluate("document.querySelector('.ui-chat') === box && document.activeElement.id === 'chat-input'")
    b.evaluate("document.activeElement.blur()")
    b.wait_for("!!document.querySelector('.ui-chat [role=status] a')")
    b.evaluate("box = document.querySelector('.ui-chat'); before = asked")
    b.wait_for("asked >= before + 3")
    assert b.evaluate("document.querySelector('.ui-chat') === box")
