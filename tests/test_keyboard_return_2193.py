"""Keyboard exits in a loopback browser with synthetic tasks and an in-memory chat."""
import pytest

from test_chat_page import served  # noqa: F401 - fixture for chat
from test_later_draft_stays import bench, chat  # noqa: F401 - fixtures
from test_workbench import desk  # noqa: F401 - fixture for bench

pytestmark = pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")


def press(b, key):
    for kind in ("keyDown", "keyUp"):
        event = {"type": kind, "key": key, "code": key, "windowsVirtualKeyCode": {"Escape": 27, "Tab": 9, "Enter": 13}[key]}
        if kind == "keyDown" and key == "Enter":
            event["text"] = "\r"
        b.call("Input.dispatchKeyEvent", event)


def setup_page(b, width, lang, toggle):
    b.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": 812, "deviceScaleFactor": 1, "mobile": False})
    if not b.evaluate(f"document.documentElement.lang.startsWith('{lang}')"):
        # Changing the workbench language also requests a fresh index. Let that finish before selecting.
        if toggle == "language":
            b.evaluate("document.getElementById('sync').textContent=''")
        b.evaluate(f"document.getElementById('{toggle}').click()")
        if toggle == "language":
            b.wait_for("!!document.getElementById('sync').textContent")
    b.wait_for(f"document.documentElement.lang.startsWith('{lang}')")


def open_second_task(b):
    b.evaluate("document.getElementById('query').focus()")
    press(b, "Tab")
    press(b, "Tab")
    key = b.evaluate("document.activeElement.dataset.key")
    assert key and key != b.evaluate("document.querySelector('.task').dataset.key")
    press(b, "Enter")
    b.wait_for("document.activeElement.id==='detail' && !!document.querySelector('#draft')")
    return key


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("width", [375, 1440])
def test_escape_returns_to_the_same_task(bench, lang, width):
    b, _, _ = bench
    setup_page(b, width, lang, "language")
    key = open_second_task(b)
    press(b, "Escape")
    assert b.evaluate("document.activeElement.dataset.key") == key
    assert b.evaluate("document.activeElement.matches(':focus-visible') && !!document.activeElement.offsetWidth")
    if width == 375:
        open_second_task(b)
        b.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,isComposing:true}))")
        assert b.evaluate("document.activeElement.id==='detail' && document.body.classList.contains('showItem')")
        press(b, "Tab")
        assert b.evaluate("document.activeElement.matches('.back')")
        press(b, "Enter")
        assert b.evaluate("document.activeElement.dataset.key") == key
        b.evaluate("document.getElementById('menu').focus()")
        press(b, "Enter")
        press(b, "Tab")
        press(b, "Escape")
        assert b.evaluate("document.activeElement.id==='menu' && !document.body.classList.contains('showMenu')")


@pytest.mark.parametrize("empty", [True, False])
def test_refresh_losing_the_open_task_returns_to_a_visible_control(bench, empty):
    b, _, _ = bench
    setup_page(b, 375, "en", "language")
    key = open_second_task(b)
    # The next index no longer lists this task. Leave the real fixture records alone.
    b.evaluate("""(() => { const fetch = window.fetch; window.fetch = async (u, o) => {
        const r = await fetch(u, o); if (u !== '/api/workbench') return r;
        const index = await r.json(); index.tasks = %s; return Response.json(index);
    }; document.getElementById('refresh').click(); })()""" % ("[]" if empty else f"index.tasks.filter(t=>t.key!=='{key}')"))
    b.wait_for("!document.body.classList.contains('showItem')")
    assert b.evaluate("document.activeElement.matches('#query')" if empty else "document.activeElement.matches('.task')")
    assert b.evaluate("!!document.activeElement.offsetWidth")


def test_escape_cancels_only_the_workbench_dialog(bench):
    b, _, _ = bench
    setup_page(b, 375, "zh", "language")
    open_second_task(b)
    b.evaluate("document.getElementById('draft').focus()")
    b.call("Input.insertText", {"text": "草稿"})
    press(b, "Tab")
    assert b.evaluate("document.activeElement.dataset.verb") == "reply"
    press(b, "Enter")
    b.wait_for("held.length===1")
    b.evaluate("held[0].go()")
    b.wait_for("document.activeElement.id==='cancel'")
    press(b, "Escape")
    b.wait_for("!document.getElementById('confirm').open && document.activeElement.id==='draft'")
    assert b.evaluate("document.activeElement.value==='草稿' && held.length===1 && document.body.classList.contains('showItem')")


PLAN = "document.querySelector('[data-f=start]')"


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("width", [375, 1440])
def test_escape_dismisses_only_the_active_chat_layer(chat, lang, width):
    b = chat
    setup_page(b, width, lang, "lang")
    b.evaluate("""(() => { const fetch = window.fetch; window.starts = 0;
        window.fetch = (u,o) => { if (u.endsWith('/start')) starts++; return fetch(u,o); };
        document.getElementById('say').focus(); })()""")
    b.call("Input.insertText", {"text": "Fix the footer 页脚"})
    press(b, "Enter")
    b.wait_for(f"!!{PLAN}")
    for flag in ("isComposing:true", "keyCode:229", "repeat:true"):
        b.evaluate(f"document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{{key:'Escape',bubbles:true,{flag}}}))")
        assert b.evaluate(f"!!{PLAN} && document.activeElement.id==='say'")
    b.evaluate("document.getElementById('who').focus()")
    press(b, "Enter")
    assert b.evaluate("!!document.activeElement.closest('#pick')")
    press(b, "Escape")
    assert b.evaluate(f"!!{PLAN} && document.activeElement.id==='who' && document.getElementById('pick').hidden")
    b.evaluate("document.querySelector('[data-f=s4]').focus()")
    press(b, "Enter")
    b.wait_for("document.activeElement.id==='job'")
    b.evaluate("document.querySelector('[data-f=more]').focus()")
    press(b, "Enter")
    assert b.evaluate("document.activeElement.id==='words'")
    press(b, "Escape")
    assert b.evaluate(f"!!{PLAN} && document.activeElement.id==='job'")
    if width == 375:
        press(b, "Escape")
        assert b.evaluate(f"!!{PLAN} && document.activeElement.dataset.f==='s4'")
        b.evaluate("document.getElementById('say').focus()")
    else:
        b.evaluate(f"{PLAN}.focus()")
    press(b, "Escape")
    assert b.evaluate(f"!{PLAN} && starts===0")
    assert b.evaluate("document.activeElement.id==='say' && document.activeElement.value==='Fix the footer 页脚'")
    assert b.evaluate("document.getElementById('job').hidden") == (width == 375)


def test_escape_during_composition_does_not_close_a_reply(chat):
    b = chat
    b.evaluate("document.querySelector('[data-f=s4]').click()")
    b.wait_for("!!document.querySelector('[data-f=more]')")
    b.evaluate("document.querySelector('[data-f=more]').click()")
    b.call("Input.imeSetComposition", {"text": "ni", "selectionStart": 2, "selectionEnd": 2})
    press(b, "Escape")
    assert b.evaluate("document.activeElement.id==='words'")
    b.call("Input.insertText", {"text": "你"})
    assert b.evaluate("document.activeElement.value==='你'")
    # Some key events lack both IME flags even though composition has not ended.
    b.evaluate("document.activeElement.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}))")
    press(b, "Escape")
    assert b.evaluate("document.activeElement.id==='words'")
    b.evaluate("document.activeElement.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true}))")
    press(b, "Escape")
    assert b.evaluate("document.activeElement.id==='job'")
