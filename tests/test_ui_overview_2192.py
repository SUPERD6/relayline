"""The ordinary ccx ui overview, with the demo's projects and synthetic quota windows."""
import os

import pytest

from ccx import ui
from test_demo import built, server  # noqa: F401 (fixtures)
from test_ui_runs import HeadlessBrowser


pytestmark = pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER for overview layout and keyboard navigation")
OVERVIEW = '#nav a[href="#/all"]'


class OverviewBrowser(HeadlessBrowser):
    def key(self, name, code):
        for event in ("keyDown", "keyUp"):
            text = "\r" if event == "keyDown" and name == "Enter" else ""
            self.call("Input.dispatchKeyEvent", dict(type=event, key=name, code=name, windowsVirtualKeyCode=code, text=text))

    def tab_to(self, selector):
        for _ in range(30):
            self.key("Tab", 9)
            if self.evaluate(f"document.activeElement.matches('{selector}')"):
                return
        pytest.fail(f"Cannot tab to {selector}")

    def navigate(self, selector):
        self.evaluate("document.querySelector('#search').focus()")
        if selector.startswith("#nav-more"):
            self.tab_to("#nav-menu")
            self.key("Enter", 13)
        self.tab_to(selector)
        self.key("Enter", 13)


@pytest.fixture
def browser(server, monkeypatch, tmp_path):  # noqa: F811
    srv, _, _ = server
    rows = []
    monkeypatch.setattr(ui, "quota_view", lambda *args, **kwargs: rows)
    b = OverviewBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "overview")
    try:
        b.call("Emulation.setScrollbarsHidden", {"hidden": True})
        b.call("Emulation.setDeviceMetricsOverride", dict(width=375, height=812, deviceScaleFactor=1, mobile=False))
        b.call("Page.navigate", {"url": srv.url + "&/all"})
        b.wait_for("!!document.querySelector('.todo > a')")
        yield b, rows
    finally:
        b.close()


def test_overview_first_screen_and_navigation(browser):
    b, rows = browser
    for lang, used in (("en", None), ("zh", 0.47), ("en", 0.47), ("zh", None)):
        rows[:] = [dict(agent=f"vendor-{i}", reader=used is not None, used=used, projected=1.08)
                   for i in range(9)]
        b.evaluate(f"localStorage.setItem('ccx-lang','{lang}')")
        b.call("Page.reload")
        b.wait_for(f"document.documentElement.lang.startsWith('{lang}') && !!document.querySelector('.todo > a')"
                   " && document.querySelectorAll('#quota-panel .quota-window').length === 9")
        for width in (320, 375, 1440):
            height = 900 if width == 1440 else 812
            b.call("Emulation.setDeviceMetricsOverride", dict(width=width, height=height, deviceScaleFactor=1, mobile=False))
            b.wait_for("(document.querySelector('.todo').offsetTop < document.querySelector('.today').offsetTop)"
                       + (" === true" if width < 720 else " === false"))
            b.evaluate("scrollTo(0,0)")
            assert b.evaluate("document.documentElement.scrollWidth") == width
            assert b.evaluate("document.querySelector('.todo > a').getBoundingClientRect().bottom") <= height
            assert b.evaluate("!!document.querySelector('#quota-panel .quota-window').offsetWidth") == (width == 1440)
            b.evaluate("document.querySelector('#search').focus()")
            b.tab_to(OVERVIEW)
            b.key("Enter", 13)  # same hash
            b.wait_for("document.activeElement.matches('main h1')")
            b.key("Tab", 9)
            first = ".todo > a" if width < 720 else ".today a"
            assert b.evaluate(f"document.activeElement.matches('{first}')")
            b.evaluate("document.querySelector('#search').focus()")
            b.tab_to('#nav a[href="#/quota"]' if width < 720 else '.today a[href="#/quota"]')
            b.key("Enter", 13)
            b.wait_for("document.querySelectorAll('main .quota-window').length === 9")
            assert b.evaluate("document.activeElement.matches('main h1')")
            assert b.evaluate("document.querySelector('main').innerText.includes('47%')") == (used is not None)
            assert b.evaluate("document.documentElement.scrollWidth") == width
            b.evaluate("document.querySelector('#search').focus()")
            b.tab_to(OVERVIEW)
            b.key("Enter", 13)
            b.wait_for("!!document.querySelector('.todo > a') && document.activeElement.matches('main h1')")
            if width < 720:
                b.evaluate("document.querySelector('#search').focus()")
                b.tab_to("#nav button")
                b.key("Enter", 13)
                assert b.evaluate("document.activeElement.matches('#nav button[aria-expanded=true]')")
                b.tab_to("#nav .proj")
                assert b.evaluate("[...document.querySelectorAll('.tools button')].filter(x=>x.offsetWidth).length") == 3
                b.key("Escape", 27)
                assert b.evaluate("document.activeElement.matches('#nav button[aria-expanded=false]')")


def test_async_navigation_keeps_the_heading_only_until_the_user_moves(browser):
    b, _ = browser
    # Hold the actual loopback replies until we inspect the loading page and choose where to leave focus.
    for move in (False, True):
        if move:
            b.call("Page.reload")
            b.wait_for("!window.hold && !!document.querySelector('#waiting > a')")
        b.evaluate("""(() => {
          const real = window.fetch;
          window.hold = prefix => {
            const gate = window.gate = {prefix, arrived:false};
            gate.wait = new Promise(resolve => gate.release = resolve);
          };
          window.fetch = async (path, opts) => {
            const current = window.gate;
            const response = await real(path, opts);
            if (current && path.startsWith(current.prefix)) {
              current.arrived = true;
              await current.wait;
            }
            if (!current && path.startsWith('/api/conv/')) window.convPolled = true;
            return response;
          };
        })()""")
        for link, endpoint, ready, first in (
            ('#waiting > a[href^="#/conv/"]', '/api/conv/', '#saytext', 'main a[href^="/runs/"]'),
            ('#nav-more a[href="#/tokens"]', '/api/tokens?', '#tokproj', '[data-tperiod]'),
            ('#nav-more a[href="/#/runs"]', '/api/runs?', '.run-table tbody a', '[data-runfilter=project]'),
        ):
            b.evaluate(f"hold('{endpoint}')")
            b.navigate(link)
            b.wait_for("gate.arrived && document.activeElement.matches('main h1')")
            assert not b.evaluate(f"!!document.querySelector('{ready}')")
            if move:
                b.tab_to("#search")
            b.evaluate("gate.release(); window.gate = null")
            b.wait_for(f"!!document.querySelector('{ready}')")
            if move:
                assert b.evaluate("document.activeElement.id") == "search", link
            else:
                assert b.evaluate("document.activeElement.matches('main h1')"), link
                b.key("Tab", 9)
                assert b.evaluate(f"document.activeElement.matches('{first}')"), (
                    link, b.evaluate("document.activeElement.outerHTML.slice(0, 150)"))
                if ready == "#saytext":
                    b.tab_to("#saytext")  # after the demo's run notices
                    b.wait_for("window.convPolled")  # this later read must not block the next page
            b.navigate(OVERVIEW)
            b.wait_for("!!document.querySelector('#waiting > a')")


def test_menu_escape_respects_the_editor_and_composition(browser):
    b, _ = browser
    b.navigate("#nav-more .proj")
    b.wait_for("!!document.querySelector('main #leadpanel') && document.activeElement.matches('main h1')")
    b.navigate(OVERVIEW)
    b.wait_for("!!document.querySelector('#waiting > a')")
    b.navigate('#waiting > a[href^="#/conv/"]')
    b.wait_for("!!document.querySelector('#saytext')")
    b.navigate("#nav-menu")
    b.tab_to("#saytext")
    b.call("Input.insertText", {"text": "unsent draft"})
    b.key("Escape", 27)
    assert b.evaluate("document.activeElement.id === 'saytext' && document.activeElement.value === 'unsent draft'")
    b.evaluate("document.querySelector('#search').focus()")
    b.evaluate("""(() => {
      const s = window.originalSearch = document.activeElement;
      s.dispatchEvent(new CompositionEvent('compositionstart', {bubbles:true}));
      s.value = '组词';
      s.dispatchEvent(new InputEvent('input', {bubbles:true, isComposing:true, inputType:'insertCompositionText'}));
    })()""")
    b.key("Escape", 27)
    assert b.evaluate("originalSearch.isConnected && document.activeElement === originalSearch")
    assert b.evaluate("originalSearch.value === '组词' && document.querySelector('#nav-menu[aria-expanded=true]') !== null")
    assert b.evaluate("document.querySelectorAll('#nav .proj').length") == 2
    assert b.evaluate("document.activeElement.id") == "search"
    b.evaluate("originalSearch.value = 'shop-api'")
    b.evaluate("document.activeElement.dispatchEvent(new CompositionEvent('compositionend', {bubbles:true}))")
    assert b.evaluate("document.activeElement.id === 'search' && document.activeElement.value === 'shop-api'")
    assert b.evaluate("document.querySelectorAll('#nav .proj').length") == 1
    assert b.evaluate("document.querySelector('#nav .proj').textContent.includes('shop-api')")
    b.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true, isComposing:true}))")
    assert b.evaluate("document.activeElement.id") == "search"
    b.evaluate("document.activeElement.addEventListener('keydown', e => e.preventDefault(), {once:true})")
    b.key("Escape", 27)
    assert b.evaluate("document.activeElement.id") == "search"
    b.key("Escape", 27)
    assert b.evaluate("document.activeElement.matches('#nav-menu[aria-expanded=false]')")
