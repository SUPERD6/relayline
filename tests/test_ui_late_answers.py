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
  window.fetch = (path, o) => window.down ? Promise.reject(new TypeError('no network')) : !/^\\/api\\/(act|say)\\//.test(path) ? real(path, o) : new Promise(done => held.push({path, body: JSON.parse(o.body),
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


def confirmed(page):
    """The second of the two is on its way. -> browser"""
    b = two(page)
    b.evaluate("held[1].ok({cmd: 'ccx about-B', nonce: 'B'}); true")
    b.wait_for(f"{BOX}.includes('about-B')")
    b.evaluate("press('[data-do=act-run]'); true")
    b.wait_for("held.length === 3")
    return b


def test_a_button_shows_a_late_refusal_without_posting_again(page):
    b = two(page)
    b.evaluate("held[1].ok({cmd: 'ccx run button-B', nonce: 'B', spends: true}); true")
    b.wait_for(f"{BOX}.includes('button-B')")
    b.evaluate("press('[data-do=act-run]'); true")
    b.wait_for("held.length === 3")
    b.evaluate("""(() => {
      const base = window.fetch;
      window.reads = 0;
      window.fetch = (path, options) => path !== '/api/chat/result/writing' ? base(path, options)
        : Promise.resolve(new Response(JSON.stringify(++reads === 1 ? {pending:true, ok:true}
          : {ok:false, pending:false, delegated:false, reason:'busy <b>elsewhere</b>'}), {status:200}));
      held[2].ok({ok:true, started:true, cmd:'ccx run button-B', pending:true, result_url:'/api/chat/result/writing'});
      return true;
    })()""")
    b.wait_for("text('#main').includes('busy <b>elsewhere</b>')")
    assert b.evaluate("reads === 2 && held.length === 3")
    assert "button-B" in b.evaluate("text('#main')")


def button_receipts(page):
    b = confirmed(page)
    b.evaluate("""(() => {
      const base = window.fetch;
      window.receipts = [];
      window.fetch = (path, options) => path !== '/api/chat/result/edit' ? base(path, options)
        : new Promise(resolve => receipts.push((body, status = 200) => resolve(new Response(JSON.stringify(body), {status}))));
      held[2].ok({ok:true, started:true, cmd:'ccx run edit', pending:true, result_url:'/api/chat/result/edit'});
      return true;
    })()""")
    b.wait_for("receipts.length === 1")
    return b


def test_a_button_refusal_waits_for_the_chat_input_to_lose_focus(page):
    b = button_receipts(page)
    b.evaluate("location.hash = '#/'; true")
    b.wait_for("!!document.querySelector('#chat-input')")
    b.evaluate("""document.querySelector('#chat-input').focus(); write('#chat-input', 'still typing');
                  Date.real = Date.now; receipts[0]({pending:false, delegated:false, reason:'already busy'});
                  new Promise(r => setTimeout(r, 100))""")
    assert "already busy" not in b.evaluate("text('#main')")
    b.evaluate("Date.now = () => Date.real() + 60000; document.querySelector('#chat-input').blur(); true")
    b.wait_for("text('#main').includes('already busy')")
    assert b.evaluate("receipts.length === 1 && held.length === 3 && document.querySelector('#chat-input').value === 'still typing'")


@pytest.mark.parametrize("status", [503, 200])
def test_a_button_retries_only_the_receipt_after_a_failed_read(page, status):
    b = button_receipts(page)
    b.evaluate("receipts[0]({pending:true, href:'/runs/started'}); true")
    b.wait_for("""!!document.querySelector('a[href$="/runs/started"]') && receipts.length === 2""")
    message = b.evaluate("""document.querySelector('a[href$="/runs/started"]').closest('[role=status]').innerText""")
    assert "It has started" in message or "已经开始了" in message          # a run may go on for an hour: not "checking" all that time
    b.evaluate("receipts[1]({ok:false, pending:false, retryable:true, error:'cannot read record'}, " + str(status) + "); true")
    b.wait_for("receipts.length === 3")
    message = b.evaluate("""document.querySelector('a[href$="/runs/started"]').closest('[role=status]').innerText""")
    assert ("Could not confirm" in message or "暂时无法确认" in message) and "Didn't work" not in message and "没成功" not in message
    b.evaluate("receipts[2]({ok:true, pending:true, href:null}); true")
    b.wait_for("receipts.length === 4")
    assert b.evaluate("""!!document.querySelector('a[href$="/runs/started"]')""")
    b.evaluate("receipts[3]({ok:false, pending:false, delegated:false, reason:'later refusal', href:null}); true")
    b.wait_for("text('#main').includes('later refusal')")
    assert b.evaluate("""!document.querySelector('a[href$="/runs/started"]') && held.length === 3""")


def test_a_button_whose_run_ended_badly_without_a_reason_still_says_so(page):
    b = button_receipts(page)
    b.evaluate("receipts[0]({ok:false, pending:false, href:'/runs/ended'}); true")
    b.wait_for("""!!document.querySelector('a[href$="/runs/ended"]')""")
    message = b.evaluate("""document.querySelector('a[href$="/runs/ended"]').closest('[role=status]').innerText""")
    assert "without success" in message or "没做成" in message


def test_the_merge_of_a_piece_already_judged_goes_through(page):
    """Its button is among the controls: nothing waits for the person any more, so the piece has no `act`."""
    b, data = page
    b.evaluate("""(() => {
      const json = Response.prototype.json;
      Response.prototype.json = async function () {
        const data = await json.call(this);
        const piece = data.projects?.flatMap(p => p.tasks).flatMap(t => t.pieces).find(p => p.id === 'demo-r-ok');
        if (piece) piece.ctl = [{label:'b_q_merge', style:'primary', run:true, cmd:'ccx q accept q1', note:'act_merge_note'}];
        return data;
      };
    })()""")
    shop = project(data, demo.SHOP)
    task = next(t for t in shop["tasks"] if any(x["id"] == "demo-r-ok" for x in walk(t["pieces"])))
    b.evaluate(f"location.hash = '#/{shop['id']}/{task['id']}?sel=demo-r-ok'; true")
    merge = "document.querySelector('#drawer .primary[data-btn=c0]')"
    b.wait_for(f"!!{merge}")
    b.evaluate(f"{merge}.click(); true")
    b.wait_for("held.length === 1")
    b.evaluate("held[0].ok({cmd:'ccx q accept q1', nonce:'M'}); true")
    b.wait_for("!!document.querySelector('[data-do=act-run]')")
    b.evaluate("press('[data-do=act-run]'); true")
    b.wait_for("held.length === 2")
    assert b.evaluate("held[1].body") == {"nonce": "M"}


def test_two_button_results_keep_their_own_commands_after_switching_piece(page):
    b = two(page)
    b.evaluate("""(() => {
      const base = window.fetch;
      window.fetch = (path, options) => {
        if (path === '/api/chat/result/b' && location.hash !== '#/runs/only-c')
          return Promise.resolve(new Response(JSON.stringify({pending:true})));
        const receipt = path === '/api/chat/result/b' ? {delegated:false, reason:'first refused'}
          : path === '/api/chat/result/c' ? {ok:true, href:'/runs/only-c'} : null;
        return receipt ? Promise.resolve(new Response(JSON.stringify({pending:false, ...receipt}))) : base(path, options);
      };
      held[1].ok({cmd:'ccx run button-B', nonce:'B', spends:true});
      return true;
    })()""")
    b.wait_for(f"{BOX}.includes('button-B')")
    b.evaluate("press('[data-do=act-run]'); true")
    b.wait_for("held.length === 3")
    b.evaluate("""press('.piece[data-sel="demo-r-ok"]'); press('[data-btn][data-key$="|demo-r-ok"].bad'); true""")
    b.wait_for("held.length === 4")
    b.evaluate("held[3].ok({cmd:'ccx run button-C', nonce:'C', spends:true}); true")
    b.wait_for("""text('[data-actbox$="|demo-r-ok"]').includes('button-C')""")
    b.evaluate("press('[data-do=act-run]'); true")
    b.wait_for("held.length === 5")
    b.evaluate("""held[4].ok({ok:true, started:true, pending:true, cmd:'ccx run button-C', result_url:'/api/chat/result/c'});
                  held[2].ok({ok:true, started:true, pending:true, cmd:'ccx run button-B', result_url:'/api/chat/result/b'});
                  true""")
    b.wait_for("""!!document.querySelector('a[href$="/runs/only-c"]')""")
    assert b.evaluate("""document.querySelector('a[href$="/runs/only-c"]').closest('[role=status]').innerText.includes('button-C')""")
    b.evaluate("""press('a[href$="/runs/only-c"]'); true""")
    b.wait_for("location.hash === '#/runs/only-c' && text('#main').includes('first refused')")
    assert b.evaluate("""[...document.querySelectorAll('.banner')].some(n =>
                           n.innerText.includes('first refused') && n.innerText.includes('button-B') && !n.querySelector('a'))""")
    assert b.evaluate("held.length === 5")


def test_what_ran_is_not_called_failed_because_the_page_could_not_be_read_again(page):
    b = confirmed(page)
    b.evaluate("window.down = true; held[2].ok({ok: true, cmd: 'ccx about-B'}); true")
    b.wait_for("text('#main').includes('ccx about-B')")
    assert "Didn't work" not in b.evaluate("text('#main')")


def test_a_failure_is_said_when_another_piece_is_on_the_screen(page):
    b = confirmed(page)
    b.evaluate("press('.piece[data-sel=\"demo-r-ok\"]'); held[2].no('B went wrong'); true")
    b.wait_for("text('#main').includes('B went wrong')")


def test_an_answer_that_nobody_waits_for_leaves_the_caret_alone(page):
    b = two(page)
    b.evaluate("held[1].ok({cmd: 'ccx about-B', nonce: 'B'}); true")
    b.wait_for(f"{BOX}.includes('about-B')")
    still = "(async () => { window.box = document.querySelector('[data-do=act-run]'); await new Promise(r => setTimeout(r, 400)); return box.isConnected; })()"
    b.wait_for(still)                                      # the page has drawn all it had to fetch
    b.evaluate("held[0].ok({cmd: 'x', nonce: 'A'}); new Promise(r => setTimeout(r, 100))")
    assert b.evaluate("box.isConnected")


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


def test_the_next_reply_waits_until_the_first_has_ended(page):
    b = reply(page)
    b.evaluate("write('#saytext', 'the second'); press('[data-do=say-prep]'); true")
    b.evaluate(SENT)
    assert b.evaluate("held.length") == 2
    b.evaluate("press('[data-do=say-prep]'); true")
    b.wait_for("held.length === 3 && held[2].body.text === 'the second'")
    b.evaluate("held[2].ok({nonce: 'two', to: 'claude', reply_to: 1, thread: 'x', cmd: 'ccx reply'}); true")
    b.wait_for("text('#saybox').includes('the second')")


def test_a_reply_that_did_not_get_there_is_shown_until_it_is_put_away(page):
    b = reply(page)
    b.evaluate("write('#saytext', 'the second'); held[1].no('the board is locked'); true")
    b.wait_for("text('#saybox').includes('the board is locked') && text('#saybox').includes('the first')")
    b.evaluate("write('#saytext', 'the second, longer'); press('[data-do=say-prep]'); true")
    b.wait_for("held.length === 3")
    b.evaluate("held[2].ok({nonce: 'two', to: 'claude', reply_to: 1, thread: 'x', cmd: 'ccx reply'}); true")
    b.wait_for("text('#saybox').includes('the second, longer')")
    assert "the first" in b.evaluate("text('#saybox')")
    b.evaluate("press('[data-do=say-drop]'); true")
    assert "the first" not in b.evaluate("text('#saybox')") and "the second, longer" in b.evaluate("text('#saybox')")


def test_a_reply_that_did_not_get_there_is_said_on_another_page_and_kept(page):
    b = reply(page)
    b.evaluate("window.back = location.hash; write('#saytext', 'the second'); location.hash = '#/all'; true")
    b.wait_for("!document.querySelector('#saytext')")
    b.evaluate("held[1].no('the board is locked'); true")
    b.wait_for("text('#main').includes('the board is locked')")
    b.evaluate("location.hash = back; true")
    b.wait_for("text('#saybox').includes('the first') && document.querySelector('#saytext').value === 'the second'")


def test_a_failure_waits_until_the_page_may_be_drawn(page):
    """The home page is not redrawn while the chat box there has the focus."""
    b = confirmed(page)
    b.evaluate("location.hash = '#/'; true")
    b.wait_for("!!document.querySelector('#chat-input')")
    b.evaluate("document.querySelector('#chat-input').focus(); Date.real = Date.now; held[2].no('B went wrong'); new Promise(r => setTimeout(r, 100))")
    assert "B went wrong" not in b.evaluate("text('#main')")
    b.evaluate("Date.now = () => Date.real() + 60000; document.querySelector('#chat-input').blur(); true")          # a minute later
    b.wait_for("text('#main').includes('B went wrong')")


def test_a_reply_that_begins_with_an_empty_line_leaves_the_box_too(page):
    """A textarea drops the first line break of what it is drawn with."""
    b = reply(page)
    b.evaluate("held[1].no('again'); true")
    b.wait_for("text('#saybox').includes('again')")
    b.evaluate("write('#saytext', '\\nthe third'); document.querySelector('[data-do=lang]').click(); true")
    b.evaluate("press('[data-do=say-prep]'); true")
    b.wait_for("held.length === 3")
    b.evaluate("held[2].ok({nonce: 'three', to: 'claude', reply_to: 1, thread: 'x', cmd: 'ccx reply'}); true")
    b.wait_for("!!document.querySelector('[data-do=say-run]')")
    b.evaluate("press('[data-do=say-run]'); true")
    b.wait_for("held.length === 4")
    b.evaluate(SENT.replace("held[1]", "held[3]"))
    assert b.evaluate("document.querySelector('#saytext').value") == ""
