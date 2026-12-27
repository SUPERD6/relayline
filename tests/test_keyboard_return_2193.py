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


def redraw_tasks(b, tasks, *, poll=False):
    """Change the index returned to the real page, waiting for a redraw rather than a fixed delay."""
    b.evaluate("""(() => {
        window.oldTask = document.querySelector('.task');
        const fetch = window.fetch;
        window.fetch = async (u,o) => {
            const r = await fetch(u,o);
            if (u !== '/api/workbench') return r;
            const index = await r.json(), rows = index.tasks;
            index.tasks = %s;
            return Response.json(index);
        };
    })()""" % tasks)
    if not poll:
        b.evaluate("document.getElementById('refresh').click()")
    b.wait_for("!oldTask.isConnected")


@pytest.mark.parametrize("empty", [False, True])
def test_refresh_removes_automatic_selection_while_reading_details(bench, empty):
    b, _, _ = bench
    setup_page(b, 1440, "en", "language")
    assert b.evaluate("!document.body.classList.contains('showItem')")
    b.evaluate("document.querySelector('.task:last-child').focus()")
    press(b, "Tab")
    assert b.evaluate("document.activeElement.matches('#detail button')")
    key = b.evaluate("document.querySelector('.task[aria-current=true]').dataset.key")
    redraw_tasks(b, "[]" if empty else f"rows.filter(t=>t.key!=='{key}')")
    assert b.evaluate("document.activeElement.matches('#query')" if empty else
                      "document.activeElement.matches('.task[aria-current=true]')")
    assert b.evaluate("!!document.activeElement.offsetWidth")


@pytest.mark.parametrize("where", ["returned", "tabbed", "removed", "search"])
def test_refresh_keeps_keyboard_position_in_task_list(bench, where):
    b, _, _ = bench
    setup_page(b, 375, "zh", "language")
    key = open_second_task(b)
    press(b, "Escape")
    if where in ("tabbed", "removed"):
        press(b, "Tab")
        assert b.evaluate("document.activeElement.dataset.key") != key
    if where == "search":
        b.evaluate("document.getElementById('query').focus()")
    before = b.evaluate("document.activeElement.dataset.key || document.activeElement.id")
    assert before
    if where == "removed":
        redraw_tasks(b, f"rows.filter(t=>t.key!=='{before}')")
        assert b.evaluate("document.activeElement.dataset.key") == key
    else:
        redraw_tasks(b, "rows.slice().reverse()", poll=where == "returned")
        assert b.evaluate("document.activeElement.dataset.key || document.activeElement.id") == before


def test_escape_while_loading_a_task_does_not_lose_the_returned_focus(bench):
    b, _, _ = bench
    setup_page(b, 1440, "en", "language")
    b.evaluate("""(() => { const fetch = window.fetch;
        window.fetch = async (u,o) => {
            const r = await fetch(u,o);
            if (u.startsWith('/api/workbench/')) await new Promise(resolve => window.release = resolve);
            return r;
        };
        document.querySelector('.task').focus();
    })()""")
    key = b.evaluate("document.activeElement.dataset.key")
    press(b, "Enter")
    b.wait_for("!!window.release")
    press(b, "Escape")
    assert b.evaluate("document.activeElement.dataset.key") == key
    b.evaluate("release()")
    b.wait_for("!!document.querySelector('#detail h1')")
    assert b.evaluate("document.activeElement.dataset.key") == key


@pytest.mark.parametrize("width", [375, 1440])
def test_escape_cancels_loading_the_duplicate_job_before_the_plan(chat, width):
    b = chat
    setup_page(b, width, "zh", "lang")
    # Make a duplicate in the in-memory chat demo, then open it via the plan's own button.
    for n in range(2):
        b.evaluate("document.getElementById('say').focus()")
        b.call("Input.insertText", {"text": "Codex 写，改一下页脚"})
        press(b, "Enter")
        b.wait_for(f"!!{PLAN}")
        if not n:
            b.evaluate(f"{PLAN}.focus()")
            press(b, "Enter")
            b.wait_for("document.activeElement.id==='job'")
            press(b, "Escape")
    b.evaluate("""(() => { const fetch = window.fetch; window.writes = [];
        window.fetch = async (u,o) => {
            if (u.endsWith('/start') || u.endsWith('/confirm')) writes.push(u);
            const r = await fetch(u,o);
            if (!u.endsWith('/job')) return r;
            const data = await r.json();
            await new Promise(resolve => window.release = resolve);
            return Response.json(data);
        };
        document.querySelector('[data-f=same]').focus();
    })()""")
    press(b, "Enter")
    b.wait_for("!!window.release")
    press(b, "Escape")
    assert b.evaluate("document.activeElement.dataset.f==='same'")
    b.evaluate("release(); new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))")
    assert b.evaluate("document.getElementById('job').hidden && document.activeElement.dataset.f==='same'")
    assert b.evaluate(f"!!{PLAN} && writes.length===0 && document.getElementById('say').value==='Codex 写，改一下页脚'")
    press(b, "Escape")
    assert b.evaluate(f"!{PLAN} && document.activeElement.id==='say' && writes.length===0")


@pytest.mark.parametrize("outside", ["#theme", "#jobs .item"])
def test_escape_outside_the_composer_keeps_the_explicit_project_and_agent(chat, outside):
    b = chat
    setup_page(b, 1440, "en", "lang")
    b.evaluate("""(() => { const fetch = window.fetch; window.plans = [];
        window.fetch = (u,o) => { if (u.endsWith('/plan')) plans.push(JSON.parse(o.body)); return fetch(u,o); };
        const p = document.getElementById('project'); p.value='p-docs'; p.dispatchEvent(new Event('change'));
        document.getElementById('who').click(); document.querySelector('[data-f=to-codex]').click();
    })()""")
    press(b, "Escape")
    b.evaluate("document.getElementById('say').focus()")
    b.call("Input.insertText", {"text": "Fix the footer"})
    press(b, "Enter")
    b.wait_for(f"!!{PLAN}")
    b.evaluate(f"document.querySelector('{outside}').focus()")
    press(b, "Escape")
    assert b.evaluate(f"!!{PLAN} && document.activeElement.matches('{outside}')")
    b.evaluate("document.getElementById('say').focus()")
    press(b, "Enter")
    b.wait_for("plans.length===2")
    assert b.evaluate("plans.map(p=>[p.project,p.wish.to.agent])") == [["p-docs", "codex"]] * 2
    # A fresh sentence distinguishes a manual project selection from reusing the last plan's project.
    b.wait_for("document.getElementById('send').getAttribute('aria-disabled')==='false'")
    b.call("Input.insertText", {"text": " again"})
    press(b, "Enter")
    b.wait_for("plans.length===3")
    assert b.evaluate("plans[2].project") == "p-docs"


@pytest.mark.parametrize("change", ["target_finished", "previous_gone", "poll_late", "cancel", "target_gone"])
def test_opening_a_job_across_a_chat_poll(chat, served, change):
    b, demo = chat, served.api.api
    setup_page(b, 1440, "en", "lang")
    b.evaluate("document.querySelector('[data-f=s4]').focus()")
    press(b, "Enter")
    b.wait_for("document.activeElement.id==='job'")
    if change in ("cancel", "target_gone"):
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        b.call("Input.insertText", {"text": "keep this edit"})
    # Delay the first detail for the running job. Also control which side of the next poll it reaches.
    b.evaluate("""(() => {
        const fetch = window.fetch;
        window.errors = [];
        addEventListener("unhandledrejection", e => errors.push(String(e.reason)));
        addEventListener("error", e => errors.push(e.message));
        window.fetch = async (u,o) => {
            const r = await fetch(u,o);
            if (u.endsWith('/look') && window.holdPoll && !window.releasePoll)
                await new Promise(resolve => window.releasePoll = resolve);
            if (!u.endsWith('/job') || JSON.parse(o.body).id !== 's2' || window.release) return r;
            const old = await r.json();
            window.beforePoll = old.data.job.state;
            await new Promise(resolve => window.release = resolve);
            return Response.json(old);
        };
        document.querySelector('[data-f=s2]').focus();
    })()""")
    press(b, "Enter")
    b.wait_for("window.beforePoll==='running' && !!window.release")
    if change == "poll_late":
        b.evaluate("window.holdPoll = true")
    # Wake the real /changes long poll in the in-memory demo. No button refresh or synthetic DOM updates.
    with demo.lock:
        if change == "previous_gone":
            demo.jobs.remove(demo._find("s4"))
            demo._stop({"job": "s3"})
        elif change == "target_gone":
            demo.jobs.remove(demo._find("s2"))
            demo._stop({"job": "s3"})
        else:
            demo._stop({"job": "s2"})
    if change == "poll_late":
        b.wait_for("!!window.releasePoll")
        b.evaluate("release()")
        b.wait_for("!!document.querySelector('#job [data-f=stop]')")
        b.evaluate("releasePoll()")
        b.wait_for("!!document.querySelector('.broken [data-f=s2]') && !!document.querySelector('#job [data-f=goon]')")
        return
    if change == "target_gone":
        b.wait_for("!document.querySelector('[data-f=s2]')")
        b.evaluate("document.getElementById('words').focus(); release()")
        b.wait_for("!document.getElementById('toast').hidden")
        b.evaluate("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))")
        assert b.evaluate("errors") == []
        assert b.evaluate("document.querySelector('[data-f=s4]').getAttribute('aria-current')==='true'")
        assert b.evaluate("document.activeElement.id==='words' && document.activeElement.value==='keep this edit'")
        return
    if change == "previous_gone":
        b.wait_for("!document.querySelector('[data-f=s4]')")
    else:
        b.wait_for("!!document.querySelector('.broken [data-f=s2]')")
    if change == "cancel":
        press(b, "Escape")
    b.evaluate("release(); new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))")
    if change == "cancel":
        assert b.evaluate("document.querySelector('[data-f=s4]').getAttribute('aria-current')==='true'")
        assert b.evaluate("document.activeElement.dataset.f==='s2'")
        assert b.evaluate("document.getElementById('words').value") == "keep this edit"
    else:
        b.wait_for("document.querySelector('[data-f=s2]').getAttribute('aria-current')==='true'")
        assert b.evaluate("document.activeElement.id==='job'")
        action = "goon" if change == "target_finished" else "stop"
        assert b.evaluate(f"!!document.querySelector('#job [data-f={action}]')")
