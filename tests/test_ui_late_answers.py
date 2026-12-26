"""The page's buttons and replies when the server's answers come late or out of order (#2086, #2087): the real app.js in a real
browser over the demo's data; the answers in question are held back and given by the test. No AI, nothing is stopped."""
import json
import os

import pytest

from ccx import demo
from test_demo import built, get, project, server, walk  # noqa: F401 (two are fixtures)
from test_ui_runs import HeadlessBrowser

pytestmark = pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")

HOLD = """(() => {
  const real = window.fetch;
  window.held = [];
  window.fetch = (path, o) => !/^\\/api\\/(act|say)\\//.test(path) ? real(path, o) : new Promise(done => held.push({path, body: JSON.parse(o.body),
    ok: d => done(new Response(JSON.stringify(d), {status: 200})), no: e => done(new Response(JSON.stringify({error: e}), {status: 400}))}));
  window.press = q => document.querySelector(q).click();
  window.write = (q, text) => { const el = document.querySelector(q); el.value = text; el.dispatchEvent(new Event('input', {bubbles: true})); };
  window.text = q => document.querySelector(q)?.innerText ?? '';
  return true;
})()"""


@pytest.fixture
def page(server, tmp_path):  # noqa: F811
    srv, _, _ = server
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        b.evaluate("1")
        b.call("Page.navigate", {"url": srv.url})
        b.wait_for("!!document.querySelector('#chat-input')")
        b.evaluate(HOLD)
        yield b, json.loads(get(srv, "/api/data")[2])
    finally:
        b.close()


def two(page):
    """Two pieces with a button of their own, the first of which was pressed before the second. -> (browser, the keys)"""
    b, data = page
    shop = project(data, demo.SHOP)
    task = next(t for t in shop["tasks"] if any(x["id"] == "demo-r-review" for x in walk(t["pieces"])))
    b.evaluate(f"location.hash = '#/{shop['id']}/{task['id']}'; true")
    for n, pid in enumerate(("demo-r-ok", "demo-r-review")):
        b.wait_for(f"!!document.querySelector('.piece[data-sel=\"{pid}\"]')")
        b.evaluate(f"press('.piece[data-sel=\"{pid}\"]'); press('[data-btn][data-key$=\"|{pid}\"].bad'); true")
        b.wait_for(f"held.length === {n + 1}")
    assert [x["piece"] for x in b.evaluate("held.map(h => h.body)")] == ["demo-r-ok", "demo-r-review"]
    return b


BOX = "text('[data-actbox$=\"|demo-r-review\"]')"


def test_a_late_answer_about_another_button_is_dropped(page):
    b = two(page)
    b.evaluate("held[1].ok({cmd: 'ccx about-B', nonce: 'B'}); true")
    b.wait_for(f"{BOX}.includes('about-B')")
    b.evaluate("held[0].ok({cmd: 'ccx about-A', nonce: 'A'}); new Promise(r => setTimeout(r, 200))")
    assert "about-B" in b.evaluate(BOX) and "about-A" not in b.evaluate(BOX)
    b.evaluate("press('[data-do=act-run]'); true")
    b.wait_for("held.length === 3")
    assert b.evaluate("held[2].body") == {"nonce": "B"}


def test_a_late_refusal_about_another_button_is_dropped_too(page):
    b = two(page)
    b.evaluate("held[0].no('A cannot'); new Promise(r => setTimeout(r, 200))")
    assert "A cannot" not in b.evaluate(BOX)
    b.evaluate("held[1].ok({cmd: 'ccx about-B', nonce: 'B'}); true")
    b.wait_for(f"{BOX}.includes('about-B')")


@pytest.mark.parametrize("ok", [True, False])
def test_what_was_confirmed_ends_without_closing_the_next_box(page, ok):
    b, data = page
    b = two(page)
    b.evaluate("held[1].ok({cmd: 'ccx about-B', nonce: 'B'}); true")
    b.wait_for(f"{BOX}.includes('about-B')")
    b.evaluate("press('[data-do=act-run]'); true")
    b.wait_for("held.length === 3")
    b.evaluate("press('.piece[data-sel=\"demo-r-ok\"]'); press('[data-btn][data-key$=\"|demo-r-ok\"].bad'); true")
    b.wait_for("held.length === 4")
    b.evaluate("held[3].ok({cmd: 'ccx about-C', nonce: 'C'}); true")
    b.wait_for("text('[data-actbox$=\"|demo-r-ok\"]').includes('about-C')")
    b.evaluate("held[2]." + ("ok({ok: true, cmd: 'ccx about-B'})" if ok else "no('B went wrong')") + "; true")
    b.wait_for("text('#main').includes('" + ("ccx about-B" if ok else "B went wrong") + "')")       # said, though its box is gone
    assert "about-C" in b.evaluate("text('[data-actbox$=\"|demo-r-ok\"]')")


def reply(page):
    """A reply on its way. -> browser"""
    b, data = page
    c = next(c for c in data["conversations"] if c["name"] == demo.SHOP)
    b.evaluate(f"location.hash = '#/conv/{c['id']}'; true")
    b.wait_for("!!document.querySelector('.main a[href^=\"#/conv/\"], #main a[href*=\"/conv/\"]')")
    href = b.evaluate("[...document.querySelectorAll('#main a')].map(a => a.getAttribute('href')).find(h => h.split('/').length === 4)")
    b.evaluate(f"location.hash = {json.dumps(href)}; true")
    b.wait_for("!!document.querySelector('#saytext')")
    b.evaluate("write('#saytext', 'the first'); press('[data-do=say-prep]'); true")
    b.wait_for("held.length === 1")
    b.evaluate("held[0].ok({nonce: 'one', to: 'claude', reply_to: 1, thread: 'x', cmd: 'ccx reply'}); true")
    b.wait_for("!!document.querySelector('[data-do=say-run]')")
    b.evaluate("press('[data-do=say-run]'); true")
    b.wait_for("held.length === 2 && held[1].body.nonce === 'one'")
    return b


SENT = "held[1].ok({posted: {id: 9, thread: 'x'}}); new Promise(r => setTimeout(r, 500))"


def test_what_is_written_while_a_reply_is_on_its_way_stays(page):
    b = reply(page)
    b.evaluate("write('#saytext', 'the second'); true")
    b.evaluate(SENT)
    assert b.evaluate("document.querySelector('#saytext').value") == "the second"


def test_a_reply_that_was_sent_is_gone_from_the_box(page):
    b = reply(page)
    b.evaluate(SENT)
    assert b.evaluate("document.querySelector('#saytext').value") == ""


def test_the_next_reply_waits_for_its_own_yes(page):
    """Pressed while the first is on its way: the first's end does not take its box away, nor does the first's answer fill it."""
    b = reply(page)
    b.evaluate("write('#saytext', 'the second'); press('[data-do=say-prep]'); true")
    b.wait_for("held.length === 3")
    b.evaluate(SENT)
    b.evaluate("held[2].ok({nonce: 'two', to: 'claude', reply_to: 1, thread: 'x', cmd: 'ccx reply'}); true")
    b.wait_for("text('#saybox').includes('the second')")
    b.evaluate("press('[data-do=say-run]'); true")
    b.wait_for("held.length === 4 && held[3].body.nonce === 'two'")
