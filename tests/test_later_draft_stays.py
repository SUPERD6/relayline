"""What the person goes on to write while the page waits for ccx is the next message: only what was sent leaves the box, on the
workbench, on the board page and in the chat. A real browser; the answers are held back. No AI."""
import json
import os

import pytest

from ccx import board, ui
from test_chat_page import served  # noqa: F401 - a fixture
from test_ui_late_answers import SENT, page, reply  # noqa: F401 - a fixture
from test_demo import built, project, server  # noqa: F401 - what `page` needs
from test_ui_runs import HeadlessBrowser
from test_workbench import _run, _serve, desk  # noqa: F401 - a fixture

pytestmark = pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
HOLD = """(()=>{const real=window.fetch;window.held=[];window.fetch=(u,o)=>/\\/(prepare|confirm|go_on)$/.test(u)?
    new Promise((done,fail)=>held.push({u:String(u),body:JSON.parse(o.body),go:()=>{const r=real(u,o);done(r);return r.then(()=>1)},
      no:e=>done(new Response(JSON.stringify({error:e}),{status:409})),cut:()=>fail(new TypeError('cut'))})):real(u,o)})()"""
WRITE = "(()=>{const w=document.querySelector(%s);w.value=%s;w.dispatchEvent(new Event('input',{bubbles:true}))})()"


def write(b, box, *texts):
    for text in texts:
        b.evaluate(WRITE % (json.dumps(box), json.dumps(text)))


@pytest.fixture
def bench(tmp_path, desk):  # noqa: F811
    """The workbench with two questions. -> browser, the project's folder, {thread: its key}"""
    root = tmp_path / "one"
    _run(desk.p, root, "one", check={"passed": True})
    for topic in ("a", "b"):
        board.post(root, "codex:one", "all", "@person proceed?", topic)
    keys = {r["thread"]: r["key"] for r in desk.snapshot()["tasks"] if r.get("status") == "asks"}
    srv = ui.UI(desk.p, idle_s=60, workbench=True)
    thread = _serve(srv)
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Page.navigate", {"url": srv.url})
        b.wait_for("!!document.querySelector('#decision')")
        b.evaluate(HOLD)
        yield b, root, keys
    finally:
        b.close()
        srv.stop()
        thread.join(5)


def look_at(b, key):
    b.evaluate(f"""document.querySelector('.task[data-key="{key}"]').click()""")
    b.wait_for(f"location.hash==='#task={key}' && !!document.querySelector('#draft')")


PREVIEW, DRAFT = "document.querySelector('[data-verb=reply]').click()", "document.querySelector('#draft').value"
KEPT = "[...document.querySelectorAll('#detail .block')].find(n=>/not written|没有写入/.test(n.firstChild.textContent))?.querySelector('pre').textContent"


@pytest.mark.parametrize("texts,left", [(["the second"], "the second"), (["", "the first"], "the first"), (["the first."], "."),
                                        (["the first.", "the first"], None), (["the xfirst", "the first"], None)],
                         ids=["other words", "the same again", "added", "nothing in the end", "changed and changed back"])
def test_written_while_the_preview_is_made(bench, texts, left):
    b, root, keys = bench
    look_at(b, keys["a"])
    write(b, "#draft", "the first")
    b.evaluate(PREVIEW)
    b.wait_for("held.length===1")
    write(b, "#draft", *texts)
    b.evaluate("held[0].go()")
    b.wait_for("document.querySelector('#confirm').open")
    assert "the first" in b.evaluate("document.querySelector('#preview').innerText")
    b.evaluate("document.querySelector('#commit').click()")
    b.wait_for("held.length===2")
    b.evaluate("held[1].go()")
    b.wait_for("!document.querySelector('#confirm').open")
    b.wait_for("document.querySelector('#draftError')?.classList.contains('good') && !document.querySelector('#draft')")      # answered
    assert b.evaluate(KEPT) == left
    assert [e["text"] for e in board.entries(root) if e["from"] == "user"] == ["the first"]


def over(b, box, text):
    """All that is in the box is selected and one thing put over it, as a paste does."""
    b.evaluate(f"(()=>{{const w=document.querySelector('{box}');w.focus();w.select()}})()")
    b.call("Input.insertText", {"text": text})


def test_words_put_over_the_first_are_new_and_the_first_stay_when_cancelled(bench):
    b, root, keys = bench
    look_at(b, keys["a"])
    write(b, "#draft", "the first")
    b.evaluate(PREVIEW)
    b.wait_for("held.length===1")
    over(b, "#draft", "the first, but later")
    b.evaluate("held[0].go()")
    b.wait_for("document.querySelector('#confirm').open")
    b.evaluate("document.querySelector('#cancel').click()")
    b.wait_for("!document.querySelector('#confirm').open && !!document.querySelector('#decision .block pre')")
    assert b.evaluate(DRAFT) == "the first, but later" and b.evaluate("document.querySelector('#decision .block pre').textContent") == "the first"


def test_a_preview_that_is_refused_keeps_the_first_too(bench):
    b, root, keys = bench
    look_at(b, keys["a"])
    write(b, "#draft", "the first")
    b.evaluate(PREVIEW)
    b.wait_for("held.length===1")
    write(b, "#draft", "the second")
    b.evaluate("held[0].no('too_long')")
    b.wait_for("!!document.querySelector('#decision .block pre')")
    assert b.evaluate("document.querySelector('#decision .block pre').textContent") == "the first" and b.evaluate(DRAFT) == "the second"


def test_what_was_sent_is_gone_and_what_was_cancelled_stays(bench):
    b, root, keys = bench
    look_at(b, keys["a"])
    write(b, "#draft", "the first")
    for n, button in enumerate(("#cancel", "#commit")):
        b.evaluate(PREVIEW)
        b.wait_for(f"held.length==={n + 1}")
        b.evaluate(f"held[{n}].go()")
        b.wait_for("document.querySelector('#confirm').open")
        b.evaluate(f"document.querySelector('{button}').click()")
        if button == "#cancel":
            b.wait_for("!document.querySelector('#confirm').open && document.querySelector('[data-verb=reply]')?.disabled===false")
            assert b.evaluate(DRAFT) == "the first"
    b.wait_for("held.length===3")
    b.evaluate("held[2].go()")
    b.wait_for("document.querySelector('#draftError')?.classList.contains('good') && !document.querySelector('#draft')")
    assert b.evaluate(f"({KEPT}) || ''") == ""
    assert [e["text"] for e in board.entries(root) if e["from"] == "user"] == ["the first"]


@pytest.mark.parametrize("end,said", [("no('expired')", "not written"), ("cut()", "maybe written")])
def test_both_are_there_when_the_first_did_not_get_there(bench, end, said):
    b, root, keys = bench
    look_at(b, keys["a"])
    write(b, "#draft", "the first")
    b.evaluate(PREVIEW)
    b.wait_for("held.length===1")
    write(b, "#draft", "the second")
    b.evaluate("held[0].go()")
    b.wait_for("document.querySelector('#confirm').open")
    b.evaluate("document.querySelector('#commit').click()")
    b.wait_for("held.length===2")
    b.evaluate(f"held[1].{end}")
    b.wait_for("!document.querySelector('#cancel').disabled")
    b.evaluate("document.querySelector('#cancel').click()")
    b.wait_for("!document.querySelector('#confirm').open && document.querySelector('[data-verb=reply]')?.disabled===false")
    assert b.evaluate(DRAFT) == "the second" and len(board.entries(root)) == 2
    first = "[...document.querySelectorAll('#decision .block')].map(n=>[n.querySelector('h2').textContent,n.querySelector('pre').textContent])"
    [(title, text)] = b.evaluate(first)
    assert text == "the first" and said in title
    b.evaluate("document.querySelector('#decision .block .outline:last-child').click()")
    assert b.evaluate(first) == [] and b.evaluate(DRAFT) == "the second"


def test_a_draft_about_an_item_that_left_the_list_is_above_the_list(bench):
    b, root, _ = bench
    note = board.post(root, "codex:one", "claude:lead", "built", "c")
    b.evaluate("document.querySelector('#refresh').click()")
    row = "[...document.querySelectorAll('.task')].find(n=>n.innerText.includes('built'))"
    b.wait_for(f"!!{row}")
    b.evaluate(f"{row}.click()")
    b.wait_for("document.querySelector('#detail')?.innerText.includes('built') && !!document.querySelector('#draft')")
    write(b, "#draft", "well done")
    board.post(root, "codex:one", "claude:lead", "and shipped", "c")
    b.evaluate("document.querySelector('#refresh').click()")
    b.wait_for("document.querySelector('#tasks').innerText.includes('well done')")
    assert "one · c · #" in b.evaluate("document.querySelector('#tasks .block').innerText")                 # which it was
    b.evaluate("document.querySelector('#tasks .block .outline:last-child').click()")
    b.wait_for("!document.querySelector('#tasks').innerText.includes('well done')")
    assert note


def test_the_box_stays_while_the_record_is_read_again(bench):
    b, root, keys = bench
    look_at(b, keys["a"])
    write(b, "#draft", "half a sen")
    b.evaluate("(()=>{const f=window.fetch;window.slow=null;window.fetch=(u,o)=>/[0-9a-f]{32}$/.test(u)?new Promise(d=>slow=()=>d(f(u,o))):f(u,o);"
               "const d=document.querySelector('#draft');d.focus();d.setSelectionRange(4,4)})()")
    board.post(root, "codex:one", "all", "@person proceed? I am waiting", "a")
    b.evaluate("document.querySelector('#refresh').click()")
    b.wait_for("!!window.slow || document.querySelector('#tasks').innerText.includes('half a sen')")
    caret = "document.activeElement.id==='draft' && document.activeElement.selectionStart"
    assert b.evaluate(caret) == 4
    if b.evaluate("!!window.slow"):
        b.evaluate("(()=>{window.old=document.querySelector('#draft');slow()})()")
        b.wait_for("!old.isConnected")
        assert b.evaluate(caret) == 4 and b.evaluate(DRAFT) == "half a sen"


def test_a_word_that_is_being_composed_is_not_broken_off(bench):
    b, root, keys = bench
    look_at(b, keys["a"])
    b.evaluate("document.querySelector('#draft').focus()")
    b.call("Input.imeSetComposition", {"text": "ni", "selectionStart": 2, "selectionEnd": 2})
    b.evaluate("window.old=document.querySelector('#draft')")
    board.post(root, "codex:one", "claude:lead", "built", "c")
    b.evaluate("(()=>{const f=window.fetch;window.reads=0;window.fetch=(u,o)=>{reads++;return f(u,o)}})()")
    b.evaluate("new Promise(r=>setTimeout(r,5600))")          # the page looks every 5 s
    assert b.evaluate("[old.isConnected, reads]") == [True, 0]
    b.call("Input.insertText", {"text": "你"})
    b.wait_for("document.querySelector('#tasks').innerText.includes('built')")
    assert b.evaluate(DRAFT) == "你"


def test_only_the_preview_asked_for_last_is_shown(bench):
    b, root, keys = bench
    for n, topic in enumerate("ab"):
        look_at(b, keys[topic])
        write(b, "#draft", f"about {topic}")
        b.evaluate(PREVIEW)
        b.wait_for(f"held.length==={n + 1}")
    b.evaluate("held[1].go()")
    b.wait_for("document.querySelector('#confirm').open")
    b.evaluate("held[0].go().then(()=>new Promise(r=>setTimeout(r,300)))")
    assert "about b" in b.evaluate("document.querySelector('#preview').innerText")
    b.evaluate("document.querySelector('#cancel').click()")
    look_at(b, keys["a"])
    assert b.evaluate(DRAFT) == "about a" and len(board.entries(root)) == 2


@pytest.mark.parametrize("texts,left", [(["", "the first"], "the first"), (["the first, and more"], ", and more"),
                                        (["the first.", "the first"], "")], ids=["the same again", "added", "nothing in the end"])
def test_written_while_the_board_page_sends(page, texts, left):  # noqa: F811
    b = reply(page)
    write(b, "#saytext", *texts)
    b.evaluate(SENT)
    assert b.evaluate("document.querySelector('#saytext').value") == left


def test_the_first_stays_while_its_preview_is_there_and_the_next_is_typed(page):  # noqa: F811
    b = reply(page)
    b.evaluate(SENT)
    first, ask = "[...document.querySelectorAll('#saybox pre')].map(n=>n.textContent)", "press('[data-do=say-prep]')"
    write(b, "#saytext", "one")
    b.evaluate(ask)
    b.wait_for("held.length===3")
    over(b, "#saytext", "one, but later")
    b.evaluate("held[2].ok({nonce:'n',to:'claude',reply_to:1,thread:'x',cmd:'ccx reply'})")
    b.wait_for("!!document.querySelector('[data-do=say-run]')")
    write(b, "#saytext", "one, but later!")
    assert b.evaluate(first) == ["one"] and b.evaluate("!!document.querySelector('[data-do=say-run]')")
    b.evaluate(ask)                                              # the next is asked for: the first was not sent
    b.wait_for("held.length===4")
    assert b.evaluate(first) == ["one"]
    write(b, "#saytext", "", "three")
    b.evaluate("held[3].no('no')")
    b.wait_for("document.querySelectorAll('#saybox pre').length===2")
    assert b.evaluate(first) == ["one", "one, but later!"] and b.evaluate("document.querySelector('#saytext').value") == "three"


@pytest.mark.parametrize("fails", [False, True])
def test_what_ran_is_named_beside_the_next_preview(page, fails):  # noqa: F811
    b, _ = page
    b.evaluate("""(()=>{const real=window.fetch;window.wait={};window.fetch=(u,o)=>/chat\\/(prepare|run)$/.test(u)?
        new Promise(d=>wait[u.split('/').pop()]=(x,s)=>d(new Response(JSON.stringify(x),{status:s||200}))):real(u,o)})()""")
    for cmd in ("ccx list", "ccx board"):
        write(b, "#chat-input", cmd)
        b.evaluate("(()=>{wait.prepare=null;document.querySelector('[data-chat=preview]').disabled=false;document.querySelector('[data-chat=preview]').click()})()")
        b.wait_for("!!wait.prepare")
        b.evaluate("wait.prepare({nonce:'n',cmd:%s,argv:['ccx'],brief:''})" % json.dumps(cmd))
        b.wait_for("document.querySelector('.ui-chat .cmd pre')?.textContent===" + json.dumps(cmd))
        if cmd == "ccx list":
            b.evaluate("document.querySelector('[data-chat=confirm]').click()")
            b.wait_for("!!wait.run")
    b.evaluate("wait.run({error:'no'},500)" if fails else "wait.run({href:'/runs/r-1'})")
    b.wait_for("!!document.querySelector('.ui-chat [role=status]')")
    assert "ccx list" in b.evaluate("document.querySelector('.ui-chat [role=status]').innerText")
    assert b.evaluate("document.querySelector('.ui-chat .cmd pre').textContent") == "ccx board"
    assert b.evaluate("!!document.querySelector('[data-chat=confirm]')")


def test_that_a_command_was_started_is_said_though_the_next_is_being_typed(page):  # noqa: F811
    b, _ = page
    b.evaluate("""(()=>{const real=window.fetch;window.wait={};window.fetch=(u,o)=>/chat\\/(prepare|run)$/.test(u)?
        new Promise(d=>wait[u.split('/').pop()]=x=>d(new Response(JSON.stringify(x)))):real(u,o)})()""")
    write(b, "#chat-input", "ccx list")
    b.evaluate("document.querySelector('[data-chat=preview]').click()")
    b.wait_for("!!wait.prepare")
    b.evaluate("wait.prepare({nonce:'n',cmd:'ccx list',argv:['ccx','list'],brief:''})")
    b.wait_for("!!document.querySelector('[data-chat]:not([data-chat=preview])')")
    b.evaluate("document.querySelector('[data-chat]:not([data-chat=preview])').click()")
    b.wait_for("!!wait.run")
    write(b, "#chat-input", "ccx board")
    b.evaluate("(()=>{const w=document.querySelector('#chat-input');w.focus();w.setSelectionRange(3,3);wait.run({href:'/runs/r-1'})})()")
    b.wait_for("!!document.querySelector('.ui-chat a[href=\"/runs/r-1\"]')")
    assert b.evaluate("[document.activeElement.id,document.activeElement.selectionStart,document.activeElement.value]") == ["chat-input", 3, "ccx board"]


@pytest.mark.parametrize("texts,left", [(["yes, and rename it"], ", and rename it"), (["", "yes, but rename it"], "yes, but rename it"),
                                        (["", "yes"], "yes"), (["no"], "no")], ids=["added", "written anew", "the same", "other words"])
def test_written_while_the_chat_sends(served, tmp_path, texts, left):  # noqa: F811
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    more = "document.querySelector('#job [data-f=more]')"
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('[data-f=s4]')")
        b.evaluate(HOLD + ";document.querySelector('[data-f=s4]').click()")
        b.wait_for(f"!!{more}")
        b.evaluate(more + ".click()")
        write(b, "#words", "yes")
        b.evaluate("document.querySelector('#job [data-f=sendform]').click()")
        b.wait_for("held.length===1")
        assert b.evaluate("held[0].body.say") == "yes"
        write(b, "#words", *texts)
        b.evaluate("held[0].go()")
        b.wait_for("!document.querySelector('#words') && !!document.querySelector('#job [data-f=stopsay]')")
        b.evaluate("document.querySelector('#job [data-f=stopsay]').click()")
        b.wait_for("!!document.querySelector('#words')")
        assert b.evaluate("document.querySelector('#words').value") == left
    finally:
        b.close()


@pytest.fixture
def chat(served, tmp_path):  # noqa: F811
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('[data-f=s4]')")
        b.evaluate(HOLD)
        yield b
    finally:
        b.close()


def test_words_put_over_the_sent_ones_are_new_though_they_begin_alike(chat):
    b, more = chat, "document.querySelector('#job [data-f=more]')"
    b.evaluate("document.querySelector('[data-f=s4]').click()")
    b.wait_for(f"!!{more}")
    b.evaluate(more + ".click()")
    write(b, "#words", "yes")
    b.evaluate("document.querySelector('#job [data-f=sendform]').click()")
    b.wait_for("held.length===1")
    over(b, "#words", "yes, but rename it")
    b.evaluate("held[0].go()")
    b.wait_for("!document.querySelector('#words') && !!document.querySelector('#job [data-f=stopsay]')")
    b.evaluate("document.querySelector('#job [data-f=stopsay]').click()")
    b.wait_for("!!document.querySelector('#words')")
    assert b.evaluate("document.querySelector('#words').value") == "yes, but rename it"


@pytest.mark.parametrize("texts,left", [(["Codex writes. Fix the footer, and the title"], ", and the title"), (["", "Another job"], "Another job")])
def test_written_while_a_job_is_started(chat, texts, left):
    b = chat
    b.evaluate("window.fetch=(f=>(u,o)=>u.endsWith('/start')?new Promise(d=>window.go=()=>d(f(u,o))):f(u,o))(window.fetch)")
    write(b, "#say", "Codex writes. Fix the footer")
    b.evaluate("document.querySelector('#box').requestSubmit()")
    b.wait_for("!!document.querySelector('[data-f=start]') && document.querySelector('#send').getAttribute('aria-disabled')==='false'")
    b.evaluate("document.querySelector('[data-f=start]').click()")
    b.wait_for("!!window.go")
    write(b, "#say", *texts)
    b.evaluate("go()")
    b.wait_for("document.querySelector('#jobs').innerText.includes('ix the footer')")          # it was started
    assert b.evaluate("document.querySelector('#say').value") == left


def started(b, first):
    b.evaluate("(()=>{const f=window.fetch;window.starts=[];window.fetch=(u,o)=>u.endsWith('/start')?new Promise((d,no)=>starts.push({go:()=>d(f(u,o)),"
               "no:()=>d(new Response(JSON.stringify({ok:false,error:{code:'limit',say:'too much'}})))})):f(u,o)})()")
    start(b, first, 1)


def start(b, text, n):
    write(b, "#say", "", text)
    b.evaluate("document.querySelector('#box').requestSubmit()")
    b.wait_for("!!document.querySelector('[data-f=start]') && document.querySelector('#send').getAttribute('aria-disabled')==='false'")
    b.evaluate("document.querySelector('[data-f=start]').click()")
    b.wait_for(f"starts.length==={n}")


def test_two_starts_at_once_each_keep_their_own_words(chat):
    b = chat
    started(b, "Codex writes. Fix the footer")
    start(b, "Codex writes. Fix the title", 2)
    b.evaluate("starts[0].go()")
    b.wait_for("document.querySelector('#jobs').innerText.includes('ix the footer')")
    assert b.evaluate("document.querySelector('#say').value") == "Codex writes. Fix the title"
    b.evaluate("starts[1].no()")
    b.wait_for("document.querySelector('#send').getAttribute('aria-disabled')==='false'")
    assert b.evaluate("document.querySelector('#say').value") == "Codex writes. Fix the title" and b.evaluate("!!document.querySelector('[data-f=start]')")


def test_a_job_that_did_not_start_is_in_sight_beside_the_next(chat):
    b = chat
    started(b, "Codex writes. Fix the footer")
    write(b, "#say", "", "Another job")
    b.evaluate("starts[0].no()")
    b.wait_for("!!document.querySelector('#aside pre')")
    assert b.evaluate("document.querySelector('#aside pre').textContent") == "Codex writes. Fix the footer"
    assert "too much" in b.evaluate("document.querySelector('#aside').innerText") and b.evaluate("document.querySelector('#say').value") == "Another job"
    b.call("Page.reload")
    b.wait_for("document.querySelector('#say')?.value==='Another job' && !!document.querySelector('#aside pre')")
    b.evaluate("document.querySelector('[data-f=aside0]').click()")
    b.wait_for("!document.querySelector('#aside pre')")


def test_who_was_picked_for_the_next_job_stays(chat):
    b = chat
    started(b, "Fix the footer")
    write(b, "#say", "Fix the footer, and the title")
    who = "document.querySelector('#who').textContent"
    auto = b.evaluate(who)
    b.evaluate("document.querySelector('#who').click()")
    b.evaluate("[...document.querySelectorAll('#pick-to button')].find(n=>/codex/i.test(n.textContent)).click()")
    picked = b.evaluate(who)
    assert picked != auto
    b.evaluate("starts[0].go()")
    b.wait_for("document.querySelector('#say').value===', and the title'")
    assert b.evaluate(who) == picked


@pytest.mark.parametrize("width", [900, 1400])
def test_the_words_of_a_reply_that_was_refused_stay_in_sight(chat, width):
    chat.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": 800, "deviceScaleFactor": 1, "mobile": False})
    b, more = chat, "document.querySelector('#job [data-f=more]')"
    b.evaluate("document.querySelector('[data-f=s4]').click()")
    b.wait_for(f"!!{more}")
    b.evaluate(more + ".click()")
    write(b, "#words", "yes")
    b.evaluate("document.querySelector('#job [data-f=sendform]').click()")
    b.wait_for("held.length===1")
    write(b, "#words", "no")
    b.evaluate("held[0].cut()")
    b.wait_for("!!document.querySelector('#aside pre')")
    assert b.evaluate("document.querySelector('#aside pre').innerText") == "yes" and b.evaluate("document.querySelector('#words').value") == "no"
    assert "not certain" in b.evaluate("document.querySelector('#aside').innerText")
    assert b.evaluate("document.querySelector('#aside pre').getClientRects().length") == 1                 # it can be seen


@pytest.mark.parametrize("next_one,shown", [("Another job", True), ("Fix the footer, and the title", False)])
def test_a_job_that_was_to_tell_its_plan_first_is_not_dropped_without_a_word(chat, next_one, shown):
    b = chat
    write(b, "#say", "Fix the footer")
    b.evaluate("document.querySelector('#box').requestSubmit()")
    b.wait_for("!!document.querySelector('[data-f=first]') && document.querySelector('#send').getAttribute('aria-disabled')==='false'")
    b.evaluate("(()=>{const f=window.fetch;window.fetch=(u,o)=>u.endsWith('/plan')?new Promise(d=>window.go=()=>d(f(u,o))):f(u,o)})()")
    b.evaluate("document.querySelector('[data-f=first]').click()")
    b.wait_for("!!window.go")
    write(b, "#say", *(["", next_one] if shown else [next_one]))
    b.evaluate("go()")
    if shown:
        b.wait_for("document.querySelector('#aside pre')?.innerText==='Fix the footer'")
    else:
        b.wait_for("!document.querySelector('#toast').hidden")
    assert b.evaluate("document.querySelector('#say').value") == next_one


def test_who_is_typing_the_next_job_is_not_led_away_nor_broken_off(chat):
    b = chat
    started(b, "Fix the footer")
    b.evaluate("(()=>{const w=document.querySelector('#say');w.focus();w.setSelectionRange(99,99)})()")
    b.call("Input.insertText", {"text": ", and "})
    b.call("Input.imeSetComposition", {"text": "ni", "selectionStart": 2, "selectionEnd": 2})
    b.evaluate("(starts[0].go(),new Promise(r=>setTimeout(r,1500)))")
    assert b.evaluate("document.querySelector('#say').value") == "Fix the footer, and ni"
    b.call("Input.insertText", {"text": "你"})
    b.wait_for("document.querySelector('#say').value===', and 你'")
    b.wait_for("document.querySelector('#jobs').innerText.includes('ix the footer')")
    b.evaluate("new Promise(r=>setTimeout(r,800))")                 # until the job that started would have been opened
    assert b.evaluate("[document.activeElement.id,document.querySelector('#job').hidden]") == ["say", True]


def test_who_writes_about_another_job_stays_there_when_one_starts(chat):
    b = chat
    started(b, "Fix the footer")
    b.evaluate("document.querySelector('[data-f=s4]').click()")
    b.wait_for("!!document.querySelector('#job [data-f=more]')")
    b.evaluate("document.querySelector('#job [data-f=more]').click()")
    write(b, "#words", "and this")
    b.evaluate("(document.querySelector('#words').focus(),starts[0].go(),new Promise(r=>setTimeout(r,1500)))")
    assert b.evaluate("document.querySelector('#say').value") == ""
    assert b.evaluate("[document.activeElement.id,document.activeElement.value]") == ["words", "and this"]


def test_a_word_is_composed_to_its_end_before_say_more_closes(chat):
    b, more = chat, "document.querySelector('#job [data-f=more]')"
    b.evaluate("document.querySelector('[data-f=s4]').click()")
    b.wait_for(f"!!{more}")
    b.evaluate(more + ".click()")
    write(b, "#words", "yes")
    b.evaluate("document.querySelector('#job [data-f=sendform]').click()")
    b.wait_for("held.length===1")
    b.evaluate("(()=>{const f=window.fetch;window.fetch=(u,o)=>u.endsWith('/look')&&window.looks?new Promise(d=>looks.push(()=>d(f(u,o)))):f(u,o);window.looks=[];held[0].go()})()")
    b.wait_for("looks.length>0")                                   # the answer is there, the page reads what there is now
    b.evaluate("(()=>{const w=document.querySelector('#words');w.focus();w.setSelectionRange(9,9)})()")
    b.call("Input.imeSetComposition", {"text": "ni", "selectionStart": 2, "selectionEnd": 2})
    b.evaluate("((l=>{window.looks=null;l.forEach(go=>go())})(looks),new Promise(r=>setTimeout(r,600)))")
    assert b.evaluate("document.querySelector('#words')?.value") == "yesni"
    b.call("Input.insertText", {"text": "你"})
    b.wait_for("!document.querySelector('#words')")


def test_a_word_is_composed_to_its_end_before_a_reply_that_went_leaves_the_board_page(page):  # noqa: F811
    b = reply(page)
    b.evaluate("(()=>{const w=document.querySelector('#saytext');w.focus();w.setSelectionRange(99,99)})()")
    b.call("Input.imeSetComposition", {"text": "ni", "selectionStart": 2, "selectionEnd": 2})
    b.evaluate(SENT)
    assert b.evaluate("document.querySelector('#saytext').value") == "the firstni"
    b.call("Input.insertText", {"text": "你"})
    b.wait_for("document.querySelector('#saytext').value==='你'")
