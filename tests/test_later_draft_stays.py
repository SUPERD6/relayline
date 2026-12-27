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
                                        (["the first.", "the first"], None)], ids=["other words", "the same again", "added", "nothing in the end"])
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
    assert b.evaluate("document.activeElement.id==='draft' && document.activeElement.selectionStart") == 4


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
    b.evaluate("(()=>{const w=document.querySelector('#words');w.focus();w.select()})()")
    b.call("Input.insertText", {"text": "yes, but rename it"})                     # one change, as from an input method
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
