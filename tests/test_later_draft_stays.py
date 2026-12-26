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
    new Promise(done=>held.push({u:String(u),body:JSON.parse(o.body),go:()=>done(real(u,o))})):real(u,o)})()"""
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


@pytest.mark.parametrize("texts", [["the second"], ["", "the first"]], ids=["other words", "the same words again"])
def test_written_while_the_preview_is_made(bench, texts):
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
    assert b.evaluate(KEPT) == texts[-1]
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


def test_only_the_preview_asked_for_last_is_shown(bench):
    b, root, keys = bench
    for n, topic in enumerate("ab"):
        look_at(b, keys[topic])
        write(b, "#draft", f"about {topic}")
        b.evaluate(PREVIEW)
        b.wait_for(f"held.length==={n + 1}")
    b.evaluate("held[1].go()")
    b.wait_for("document.querySelector('#confirm').open")
    b.evaluate("held[0].go();new Promise(r=>setTimeout(r,500))")
    assert "about b" in b.evaluate("document.querySelector('#preview').innerText")
    b.evaluate("document.querySelector('#cancel').click()")
    look_at(b, keys["a"])
    assert b.evaluate(DRAFT) == "about a" and len(board.entries(root)) == 2


def test_the_same_words_again_on_the_board_page(page):  # noqa: F811
    b = reply(page)
    write(b, "#saytext", "", "the first")
    b.evaluate(SENT)
    assert b.evaluate("document.querySelector('#saytext').value") == "the first"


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
