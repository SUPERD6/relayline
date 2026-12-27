"""The ordinary ccx ui overview, with the demo's projects and synthetic quota windows."""
import os

import pytest

from ccx import ui
from test_demo import built, server  # noqa: F401 (fixtures)
from test_ui_runs import HeadlessBrowser


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER for overview layout and keyboard navigation")
def test_overview_first_screen_and_navigation(server, monkeypatch, tmp_path):  # noqa: F811
    srv, _, _ = server
    rows = []
    monkeypatch.setattr(ui, "quota_view", lambda *args, **kwargs: rows)
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "overview")

    def key(name, code):
        for event in ("keyDown", "keyUp"):
            text = "\r" if event == "keyDown" and name == "Enter" else ""
            b.call("Input.dispatchKeyEvent", dict(type=event, key=name, code=name, windowsVirtualKeyCode=code, text=text))

    def tab_to(selector):
        for _ in range(30):
            key("Tab", 9)
            if b.evaluate(f"document.activeElement.matches('{selector}')"):
                return
        pytest.fail(f"Cannot tab to {selector}")

    overview = '#nav a[href="#/all"]'
    try:
        b.call("Emulation.setScrollbarsHidden", {"hidden": True})
        b.call("Page.navigate", {"url": srv.url + "&/all"})
        b.wait_for("!!document.querySelector('.todo > a')")
        for lang, used in (("en", None), ("zh", 0.47)):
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
                tab_to(overview)
                key("Enter", 13)  # same hash
                b.wait_for("document.activeElement.matches('main h1')")
                key("Tab", 9)
                first = ".todo > a" if width < 720 else ".today a"
                assert b.evaluate(f"document.activeElement.matches('{first}')")
                b.evaluate("document.querySelector('#search').focus()")
                tab_to('#nav a[href="#/quota"]' if width < 720 else '.today a[href="#/quota"]')
                key("Enter", 13)
                b.wait_for("document.querySelectorAll('main .quota-window').length === 9")
                assert b.evaluate("document.activeElement.matches('main h1')")
                assert b.evaluate("document.querySelector('main').innerText.includes('47%')") == (used is not None)
                assert b.evaluate("document.documentElement.scrollWidth") == width
                b.evaluate("document.querySelector('#search').focus()")
                tab_to(overview)
                key("Enter", 13)
                b.wait_for("!!document.querySelector('.todo > a') && document.activeElement.matches('main h1')")
                if width < 720:
                    b.evaluate("document.querySelector('#search').focus()")
                    tab_to("#nav button")
                    key("Enter", 13)
                    assert b.evaluate("document.activeElement.matches('#nav button[aria-expanded=true]')")
                    tab_to("#nav .proj")
                    assert b.evaluate("[...document.querySelectorAll('.tools button')].filter(x=>x.offsetWidth).length") == 3
                    key("Escape", 27)
                    assert b.evaluate("document.activeElement.matches('#nav button[aria-expanded=false]')")
    finally:
        b.close()
