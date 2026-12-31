"""`ccx ui --chat` on real records (docs/chat-page.md): a sentence typed in a browser becomes a job of a fake AI, and what is
clicked there is done. What the page itself does with odd answers: tests/test_chat_page.py."""
import os
import subprocess
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import apiread, ledger, onlyperson, projects, ui
from ccx.commands.ui import _chat
from test_chat_page import KEY, WORDS
from test_api_writes import HANGS, Writes, writes
from test_ui_runs import HeadlessBrowser

FREE = "document.getElementById('send').getAttribute('aria-disabled')==='false'"
SAY = "(()=>{const s=document.getElementById('say');s.value='%s';s.dispatchEvent(new Event('input'));document.getElementById('box').requestSubmit()})()"


class OnThePage(Writes):
    def setUp(self):
        super().setUp()
        self.pages = []
        self.srv = ui.UI(self.p, chat=True, api=lambda: _chat(self.p, False, None))
        threading.Thread(target=self.srv.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.httpd.server_close)

    def tearDown(self):
        """The page asks all the time: it ends, and what it asked last, before the folder it reads and writes goes."""
        for b in self.pages:
            b.close()
        self.srv.httpd.shutdown()
        later = mock.Mock(wraps=time, monotonic=lambda: time.monotonic() + 60)            # whoever waits for news has waited enough
        with mock.patch.object(apiread, "time", later):
            for t in threading.enumerate():
                if "process_request_thread" in t.name:
                    t.join(30)
        super().tearDown()

    def page(self):
        b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], Path(self.tmp.name) / "browser")
        self.pages.append(b)
        b.call("Page.navigate", {"url": self.srv.url})
        b.wait_for("!!document.querySelector('#agents li') && document.getElementById('project').value!==''")
        b.evaluate("localStorage.setItem('ccx-chat-lang','zh')")
        if b.evaluate("document.documentElement.lang") != "zh-CN":
            b.evaluate("document.getElementById('lang').click()")
        return b

    def shot(self, b, name):
        if folder := os.environ.get("CHAT_SHOTS"):
            import base64
            (Path(folder) / f"{name}.png").write_bytes(base64.b64decode(b.call("Page.captureScreenshot", {"captureBeyondViewport": True})["data"]))


class TestFromASentenceToAResult(OnThePage):
    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_said_shown_started_read_taken_and_undone(self):
        b = self.page()
        there = "!!document.querySelector('#job [data-f=%s]')"
        shown = "document.getElementById('job').innerText"

        def click(f, at="#job"):
            b.wait_for(FREE)
            b.evaluate(f"document.querySelector('{at} [data-f={f}]').click()")
        self.assertTrue(b.evaluate("document.getElementById('demo').hidden"))
        b.evaluate(SAY % "Codex 写，Claude 审。在 a.py 里加上 x")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        self.assertEqual(self.runs(), [])                                    # nothing starts before the click
        line = b.evaluate("document.querySelector('#reply .line').innerText")
        self.assertTrue("Codex" in line and "Claude" in line, line)
        with writes("a.py=x = 1"):
            click("start", "#reply")
            b.wait_for(there % "accept")
        self.shot(b, "done")
        row = self.ask("look")["jobs"][0]
        self.assertEqual((row["by"]["agent"], (self.work / "a.py").read_text()), ("codex", "x = 1"))
        b.evaluate("document.querySelector('#job [data-f=raw]').click()")
        click("raw-diff")
        b.wait_for(f"({shown}).includes('+x = 1')")
        self.shot(b, "raw")
        click("accept")
        b.wait_for("!" + there % "accept")
        self.assertEqual(self.ask("job", id=row["id"])["job"]["taken"], "yes")
        click("undo")
        b.wait_for(there % "yes")
        self.shot(b, "undo")
        self.assertTrue((self.work / "a.py").exists())                       # not before the second click
        click("yes")
        b.wait_for(there % "restore")
        self.assertFalse((self.work / "a.py").exists())
        click("restore")
        b.wait_for(there % "undo")
        self.assertEqual((self.work / "a.py").read_text(), "x = 1")
        # stopped half way, and on from there with another word
        b.evaluate("document.querySelector('[data-f=close]').click()")
        b.evaluate(SAY % "Codex 写，不用审。在 b.py 里加上 y")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        with writes(**HANGS):
            click("start", "#reply")
            b.wait_for(there % "stop")
        self.shot(b, "doing")
        click("stop")
        b.wait_for(there % "goon")
        self.shot(b, "stopped")
        with writes("b.py=y = 2"):
            click("goon")
            b.wait_for(there % "accept")
        self.assertEqual((self.work / "b.py").read_text(), "y = 2")
        self.shot(b, "list")
        click("raw-diff")
        b.wait_for("!!document.querySelector('#job pre')")
        with writes("b.py=y = 4"):
            click("more")
            b.evaluate("(()=>{const w=document.getElementById('words');w.value='make it 4';w.dispatchEvent(new Event('input'))})()")
            b.wait_for(FREE)
            b.evaluate("(()=>{document.querySelector('[data-f=sendform]').click();const w=document.getElementById('words'),d=new DataTransfer();w.value+=', and rename it';w.dispatchEvent(new Event('input'));d.items.add(new File(['x'],'late.txt'));w.dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))})()")
            b.wait_for("!document.querySelector('#job pre') && " + there % "accept")            # those were the round before
        click("more")                                                       # what came too late was not sent, and is still there
        b.wait_for("document.getElementById('words').value===', and rename it' && document.getElementById('formFiles').innerText.includes('late.txt')")
        click("drop0")
        click("closeform")
        # stopped to say something, and somebody else takes it over with that
        b.evaluate("document.querySelector('[data-f=close]').click()")
        b.evaluate(SAY % "Codex 写，不用审。在 c.py 里加上 z")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        with writes(**HANGS):
            click("start", "#reply")
            b.wait_for(there % "stopsay")
        click("stopsay")
        b.wait_for("document.activeElement.id==='words'")
        b.evaluate("(()=>{const w=document.getElementById('words'),n=document.getElementById('next');w.value='写成 3';w.dispatchEvent(new Event('input'));n.value='claude';n.dispatchEvent(new Event('change'))})()")
        self.shot(b, "hand-over")
        with writes("c.py=z = 3"):
            click("sendform")
            b.wait_for(there % "accept")
        self.assertEqual(((self.work / "c.py").read_text(), self.ask("look")["jobs"][0]["by"]["agent"]), ("z = 3", "claude"))
        self.shot(b, "handed-over")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_a_first_job_on_a_computer_where_ccx_knows_no_project(self):
        """#1913: the folder the page was opened in is there to work in; opened elsewhere, the page says what to do."""
        projects.save(self.p, {"projects": []})
        here = [None]
        self.srv.httpd.shutdown()
        self.srv = ui.UI(self.p, chat=True, api=lambda: _chat(self.p, False, None, here[0]))
        threading.Thread(target=self.srv.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.httpd.server_close)
        b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], Path(self.tmp.name) / "browser")
        self.pages.append(b)
        b.call("Page.navigate", {"url": self.srv.url})
        b.wait_for("!!document.querySelector('#agents li')")
        b.evaluate(SAY % "Codex 写，不用审。在 a.py 里加上 x")
        b.wait_for("document.querySelector('#reply code')?.innerText.startsWith('ccx ui --project ')")
        self.assertFalse(b.evaluate("!!document.querySelector('[data-f=start]')"))
        here[0] = self.work
        self.srv.httpd.shutdown()
        self.srv = ui.UI(self.p, chat=True, api=lambda: _chat(self.p, False, None, here[0]))
        threading.Thread(target=self.srv.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.httpd.server_close)
        b.call("Page.navigate", {"url": self.srv.url})
        b.wait_for("!!document.querySelector('#agents li') && document.getElementById('project').value!==''")
        b.evaluate(SAY % "Codex 写，不用审。在 a.py 里加上 x")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        with writes("a.py=x = 1"):
            b.evaluate("document.querySelector('[data-f=start]').click()")
            b.wait_for("!!document.querySelector('#job [data-f=accept]')")
        self.assertEqual((self.work / "a.py").read_text(), "x = 1")
        # a project made since, named once: the box shows it when the list has it, and the next sentence goes there too
        new = self.work.parent / "newproj"
        new.mkdir()
        (new / "AGENTS.md").write_text("x", encoding="utf-8")
        b.evaluate("document.querySelector('[data-f=close]').click()")
        for text in ("Codex 写，不用审。把 newproj 的标题改掉", "Codex 写，不用审。再把页脚也改了"):
            b.evaluate(SAY % text)
            b.wait_for("document.querySelector('[data-f=start]') && document.querySelector('#reply .line b')?.innerText==='newproj'")
            b.wait_for("document.getElementById('project').selectedOptions[0]?.innerText==='newproj'")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_a_pasted_screenshot_and_a_dropped_file_reach_the_ai(self):
        b = self.page()
        b.evaluate("document.getElementById('say').value='Codex 写，不用审。照截图改 a.py'")
        given = """(async()=>{const c=document.createElement('canvas');c.width=320;c.height=200;const g=c.getContext('2d');g.fillStyle='#ddd';g.fillRect(0,0,320,200);g.fillStyle='#a33';g.fillRect(40,60,240,60);
            const png=await new Promise(r=>c.toBlob(r)),of=(...f)=>{const d=new DataTransfer();f.forEach(x=>d.items.add(x));return d};
            document.getElementById('say').dispatchEvent(new ClipboardEvent('paste',{clipboardData:of(new File([png],'image.png',{type:'image/png'})),bubbles:true,cancelable:true}));
            document.body.dispatchEvent(new DragEvent('drop',{dataTransfer:of(new File(['x is 1'],'需求.txt',{type:'text/plain'}),new File(['%s'],'env.txt')),bubbles:true,cancelable:true}))})()""" % KEY
        b.evaluate(given)
        b.wait_for("document.querySelectorAll('#files li').length===3 && document.querySelectorAll('#files .wait').length===0 && !!document.querySelector('#files img')")
        self.assertIn("env.txt 里好像有密码或密钥", b.evaluate("document.querySelector('#files .warm').innerText"))
        self.shot(b, "files")
        b.evaluate("document.getElementById('box').requestSubmit()")                    # not while one is not taken
        self.assertFalse(b.evaluate("document.getElementById('toast').hidden"))
        b.evaluate("document.querySelector('#files [data-f=drop2]').click()")
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        self.shot(b, "files-plan")
        with writes("a.py=x = 1"):
            b.evaluate("document.querySelector('[data-f=start]').click()")
            b.wait_for("!!document.querySelector('#job [data-f=accept]')")
        kept = sorted(p.name.split("-", 1)[1] for p in (self.work / ".ccx" / "attached").iterdir() if p.name != ".gitignore")
        self.assertEqual((kept, b.evaluate("document.querySelectorAll('#files li').length")), (["image.png", "需求.txt"], 0))
        self.assertIn("image.png", b.evaluate("document.querySelector('#job .mine').innerText"))
        self.shot(b, "files-job")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_a_stop_during_the_review_is_seen_until_it_has_stopped(self):
        b = self.page()
        item, panel = "document.querySelector('.item').innerText", "document.getElementById('job').innerText"
        b.evaluate(SAY % "Codex 写，Claude 审。在 a.py 里加上 x")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        with writes("a.py=x = 1"), mock.patch.dict(os.environ, {"FAKE_REVIEW_HANG": "1", "FAKE_HANG_S": "8"}):
            b.evaluate("document.querySelector('[data-f=start]').click()")
            b.wait_for(f"({item}).includes('Claude 在审') && !!document.querySelector('#job [data-f=stop]') && {FREE}")
            b.evaluate("document.querySelector('#job [data-f=stop]').click()")
            b.wait_for(f"({item}).includes('正在停') && ({panel}).includes('正在停')")
            self.shot(b, "stopping")
            b.wait_for(f"({panel}).includes('停下了')")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_an_ai_that_asks_is_answered_on_the_page(self):
        rid = self.made()["id"]
        rec = ledger.load_run(self.p, rid)
        asks = {**rec, "ok": False, "result": {"status": "blocked", "summary": "", "open_questions": ["Which zone?"]}}
        ledger.write_record(self.p.runs / rid, asks)
        b = self.page()
        b.wait_for("!!document.querySelector('.needs .item')")
        b.evaluate("document.querySelector('.needs .item').click()")
        b.wait_for("!!document.querySelector('#job [data-f^=own]')")
        self.shot(b, "asks")
        text = b.evaluate("document.getElementById('job').innerText")
        self.assertTrue("Which zone?" in text and "ccx resume" not in text, text)                          # no line to type for what is answered here
        self.assertFalse(b.evaluate("!!document.querySelector('#job .primary[data-f=accept]')"))         # its question comes first
        b.evaluate("document.querySelector('#job [data-f^=own]').click()")
        b.wait_for("document.activeElement.id==='words'")
        with writes("a.py=x = 9"):
            b.evaluate("(()=>{const w=document.getElementById('words');w.value='the shop';w.dispatchEvent(new Event('input'))})()")
            b.wait_for(FREE)
            b.evaluate("document.querySelector('[data-f=sendform]').click()")
            # The question is settled. Review passed, but this job had no project check (#2175).
            b.wait_for("!document.querySelector('.needs') && !!document.querySelector('#job [data-f=accept]')")
            self.assertEqual(b.evaluate("[...document.querySelectorAll('#jobTop .acts .primary')].map(n=>n.dataset.f)"), ["more"])
            self.assertEqual(b.evaluate("document.querySelector('#job [data-f=accept]').innerText"), WORDS["zh"]["accept_anyway"])
        self.assertEqual((len(self.rounds()), (self.work / "a.py").read_text()), (2, "x = 9"))
        # out of quota: nothing said here would be an answer
        rec = max((ledger.load_run(self.p, x) for x in self.rounds()), key=lambda x: x["ts"])
        ledger.write_record(self.p.runs / rec["run_id"], {**rec, "kind": "quota", "ok": False})
        b.evaluate("window.before=1")
        b.call("Page.reload", {})
        b.wait_for("!window.before && !!document.querySelector('.needs .item')")
        b.evaluate("document.querySelector('.needs .item').click()")
        b.wait_for("!!document.querySelector('#job .card.ask')")
        self.assertFalse(b.evaluate("!!document.querySelector('#job [data-f^=own]')"))

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_a_question_of_the_queue_is_answered_on_the_page(self):
        """One without a job: with a click where there are options, else in words that nothing redraws while they are written."""
        for i, (name, question, *options) in enumerate((("pager", "Which one?", "--options", "old,new"), ("bell", "How loud?")), 1):
            self.ccx("q", "add", name, "--brief", f"fix the {name}")
            r = self.ccx("q", "hold", f"q{i}", "--question", question, *options)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        b = self.page()
        b.wait_for("document.querySelectorAll('.needs .card').length===2")
        self.assertEqual(b.evaluate("document.querySelectorAll('.needs [data-f^=own]').length"), 1)
        b.evaluate("document.querySelector('.needs [data-f^=own]').click()")
        b.wait_for("document.activeElement.id==='words'")
        self.assertIn("How loud?", b.evaluate("document.getElementById('job').innerText"))
        b.evaluate("(()=>{const w=document.getElementById('words');window.box=w;w.value='not at';w.dispatchEvent(new Event('input'))})()")
        b.evaluate("[...document.querySelectorAll('.needs .opts button')].find(n=>n.innerText==='new').click()")
        b.wait_for("document.querySelectorAll('.needs .card').length===1 && " + FREE)
        self.assertTrue(b.evaluate("document.getElementById('words')===window.box && document.activeElement===window.box && box.value==='not at'"))
        self.shot(b, "in-words")
        # closed and opened again it is still there
        b.evaluate("document.querySelector('[data-f=closeform]').click()")
        self.assertTrue(b.evaluate("document.getElementById('job').hidden && document.activeElement.dataset.f.startsWith('own')"))
        b.evaluate("document.activeElement.click()")
        b.evaluate("(()=>{const w=document.getElementById('words');w.value+=' all';w.dispatchEvent(new Event('input'))})()")
        b.evaluate("document.querySelector('[data-f=sendform]').click()")
        b.wait_for("!document.querySelector('.needs') && document.getElementById('job').hidden")
        self.assertIn("not at all", self.ccx("q", "ls", "--long").stdout)
        self.assertEqual(self.ask("look")["needs"], [])

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_what_was_undone_and_what_can_be_brought_back_is_said_as_it_is(self):
        def said(row):
            b.evaluate("window.before=1")
            b.call("Page.reload", {})
            b.wait_for("!window.before && !!document.querySelector('.item')")
            b.evaluate(f"document.querySelector('[data-f=\"{row['id']}\"]').click()")
            b.wait_for("!!document.querySelector('#job [data-f=raw]')")
            return b.evaluate("document.getElementById('job').innerText")

        def undo(row, rid):
            row = self.ask("job", id=row["id"])["job"]
            token = self.ask("undo", job=row["id"], seen=row["rev"], request_id=rid)["done"]["confirm"]["token"]
            return self.ask("confirm", token=token)["done"]["job"]
        b, row = self.page(), self.made("new.py=n = 1")
        done = undo(row, "u1")
        self.assertIn("点错了还能找回来", said(row))
        back = self.ask("undo", job=row["id"], seen=done["rev"], back=True, request_id="b")["done"]["job"]
        self.assertEqual(self.ccx("undo", back["id"], "--apply").returncode, 0)                 # that keeps nothing the page can bring back
        text = said(row)
        self.assertTrue("撤回了" in text and "找回来" not in text, text)
        row = self.made("a.py=x = 2")                          # the person commits, another AI goes on, and that is taken back
        for git in (["add", "a.py"], ["commit", "-qm", "the person"]):
            subprocess.run(["git", *git], cwd=self.work, check=True, capture_output=True)
        with writes("b.py=y = 1"):
            self.ask("go_on", job=row["id"], seen=row["rev"], to={"agent": "claude"}, request_id="g")
            self.ended(row["id"])
        undo(row, "u2")
        text = said(row)
        self.assertTrue("只撤了一部分：最后一轮之前提交过" in text and "找回来" in text, text)
        self.shot(b, "undone-in-part")


class TestTheTestCommand(OnThePage):
    """Shown, clicked once, and run after every job from then on (ccx/testcmd.py)."""
    opened_by = "user"

    def setUp(self):
        who = mock.patch.object(onlyperson, "who_types", lambda: self.opened_by)
        who.start(), self.addCleanup(who.stop)
        super().setUp()

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_shown_clicked_and_run(self):
        (self.work / "tests").mkdir()
        (self.work / "tests/test_a.py").write_text("import unittest\nclass A(unittest.TestCase):\n    def test_a(self): open('ran.txt', 'a').write('x')\n", encoding="utf-8")
        b, cmd = self.page(), "python -m unittest discover -s tests"
        box, shown = "(document.querySelector('[data-f=test]')?.innerText||'')", "document.getElementById('job').innerText"

        def click(f, at="#reply"):
            b.wait_for(FREE)
            b.evaluate(f"document.querySelector('{at} [data-f={f}]').click()")

        def times():
            f = self.work / "ran.txt"
            return len(f.read_text()) if f.exists() else 0
        b.evaluate(SAY % "Codex 写，不用审。在 a.py 里加上 x")
        b.wait_for(f"{box}.includes('{cmd[-20:]}')")
        self.assertIn(WORDS["zh"]["no_test_found"], b.evaluate("document.querySelector('#reply .line').innerText"))
        self.shot(b, "tests-found")
        click("testuse")
        b.wait_for(f"{box}.includes('{WORDS['zh']['test_will']}')")
        self.assertEqual((times(), self.runs()), (0, []))                     # the click runs nothing
        self.shot(b, "tests-agreed")
        with writes("a.py=x = 1"):
            click("start")
            b.wait_for("!!document.querySelector('#job [data-f=accept]')")
        said = b.evaluate(shown)
        self.assertTrue(cmd in said and WORDS["zh"]["check_passed"] in said, said)
        self.assertEqual(times(), 1)
        b.call("Emulation.setDeviceMetricsOverride", {"width": 1200, "height": 1500, "deviceScaleFactor": 1, "mobile": False})
        b.evaluate("document.getElementById('jobFoot').style.paddingBottom='900px'")          # a long job beside it
        self.assertLess(b.evaluate("document.getElementById('box').offsetHeight"), 150)
        b.evaluate("document.getElementById('jobFoot').style.paddingBottom=''")
        b.call("Emulation.clearDeviceMetricsOverride")
        self.shot(b, "tests-ran")
        b.evaluate("document.querySelector('[data-f=close]').click()")
        b.evaluate(SAY % "Codex 写，不用审。在 a.py 里再加上 y")
        b.wait_for(f"{box}.includes('{WORDS['zh']['test_will']}')")           # not asked again
        focus = "document.activeElement.dataset.f"
        click("testmore")
        self.assertEqual(b.evaluate(focus), "testown")
        b.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))")
        self.assertEqual((b.evaluate(focus), b.evaluate("!!document.querySelector('[data-f=testown]')")), ("testmore", False))
        click("testmore")
        b.evaluate("(()=>{const i=document.querySelector('[data-f=testown]');i.value='exit 3';i.dispatchEvent(new Event('input'))})()")
        self.shot(b, "tests-own")
        click("testsave")
        b.wait_for(f"{box}.includes('exit 3')")
        b.wait_for(f"{focus}==='testmore'")
        with writes("a.py=x = 2"):
            click("start")
            b.wait_for(f"({shown}).includes('{WORDS['zh']['check_failed']}')")
        self.assertEqual(times(), 1)
        self.shot(b, "tests-failed")
        b.evaluate("document.querySelector('[data-f=close]').click()")
        b.evaluate(SAY % "Codex 写，不用审。在 a.py 里再加上 z")
        b.wait_for(f"{box}.includes('exit 3')")
        click("testmore")
        b.evaluate("[...document.querySelectorAll('[data-f=test] .opts button')].find(x=>x.textContent==='不再跑测试').click()")
        b.wait_for("!!document.querySelector('[data-f=testuse]')")            # found, and not clicked: as in the beginning


class TestTheTestCommandOnAPageAnAiOpened(TestTheTestCommand):
    opened_by = "claude"

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_shown_clicked_and_run(self):
        """Shown, with nothing to click."""
        (self.work / "package.json").write_text('{"scripts": {"test": "vitest run"}}', encoding="utf-8")
        b = self.page()
        b.evaluate(SAY % "Codex 写，不用审。在 a.py 里加上 x")
        b.wait_for("!!document.querySelector('[data-f=test]')")
        said = b.evaluate("document.querySelector('[data-f=test]').innerText")
        self.assertTrue("npm test" in said and "vitest run" in said and WORDS["zh"]["test_yours"] in said, said)
        self.assertFalse(b.evaluate("!!document.querySelector('[data-f=test] button, [data-f=test] input')"))


class TestWhatIsAskedFirst(OnThePage):
    """Sentences that no job is made of without a word from the person, and the way to the overview (#2382)."""

    def asked(self, b, text):
        b.evaluate("(()=>{const s=document.getElementById('say');s.value='';s.dispatchEvent(new Event('input'))})()")
        b.wait_for("!document.querySelector('#reply .card')")
        b.evaluate(SAY % text)
        b.wait_for("!!document.querySelector('#reply .card')")
        return b.evaluate("document.querySelector('#reply').innerText")

    def until(self, true):
        end = time.monotonic() + 60
        while not true():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.1)

    def pick(self, b, n):
        b.wait_for(FREE)
        b.evaluate(f"document.querySelector('#reply [data-f=o{n}]').click()")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_two_jobs_of_one_sentence_go_out_one_by_one(self):
        b = self.page()
        said = self.asked(b, "分工做：Codex 在 a.py 里写 x，Claude 在 b.py 里写 y")
        self.assertIn("还不会把一件活拆给几家", said)
        self.shot(b, "ask-parts")
        self.pick(b, 0)
        b.wait_for("!!document.querySelector('#reply [data-f=start]')")
        self.assertEqual(b.evaluate("document.getElementById('say').value"), "在 a.py 里写 x，Codex 写")
        self.assertIn("在 b.py 里写 y，Claude 写", b.evaluate("document.querySelector('#reply').innerText"))         # not forgotten
        self.assertEqual(self.runs(), [])
        self.shot(b, "ask-parts-first")
        b.wait_for(FREE)
        with writes("a.py=x = 1"):
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            b.wait_for("document.getElementById('say').value==='在 b.py 里写 y，Claude 写'")
            b.wait_for("!!document.querySelector('#toast:not([hidden])')")
            self.shot(b, "ask-parts-next")
            self.until(lambda: self.ask("look")["jobs"][0]["state"] != "running")
        with writes("b.py=y = 2"):
            b.wait_for(FREE)
            b.evaluate("document.getElementById('box').requestSubmit()")
            b.wait_for("!!document.querySelector('#reply [data-f=start]')")
            self.assertNotIn("这件之后还要派", b.evaluate("document.querySelector('#reply').innerText"))
            b.wait_for(FREE)
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            self.until(lambda: len(self.ask("look")["jobs"]) == 2 and all(j["state"] != "running" for j in self.ask("look")["jobs"]))
        self.assertEqual({j["by"]["agent"] for j in self.ask("look")["jobs"]}, {"codex", "claude"})
        self.assertEqual(b.evaluate("document.getElementById('say').value"), "")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_no_part_no_file_and_no_word_is_lost_on_the_way(self):
        b = self.page()
        box, reply = "document.getElementById('say').value", "document.querySelector('#reply').innerText"
        text = "分工做：Codex 在 a.py 里写 x，Claude 在 b.py 里写 y，Gemini 在 c.py 里写 z"
        self.asked(b, text)
        b.evaluate("document.getElementById('who').click()")                 # what is clicked beside it holds for each of them
        b.wait_for("!!document.querySelector('[data-f=rev-none]')")
        b.evaluate("document.querySelector('[data-f=rev-none]').click()")
        self.pick(b, 0)
        b.wait_for("!!document.querySelector('#reply [data-f=start]')")
        b.evaluate("document.querySelector('#reply [data-f=never]').click()")                    # nothing went out yet: all of it stands there again
        b.wait_for("!document.querySelector('#reply .card')")
        self.assertEqual(b.evaluate(box), text)
        b.evaluate("(()=>{const d=new DataTransfer();d.items.add(new File(['x is 1'],'n.txt',{type:'text/plain'}));document.body.dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))})()")
        b.wait_for("document.querySelector('#files li:not(.wait)')?.innerText.includes('n.txt')")
        b.wait_for(FREE)
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for("!!document.querySelector('#reply [data-f=o0]')")
        self.pick(b, 0)
        b.wait_for("!!document.querySelector('#reply [data-f=start]')")
        b.wait_for(FREE)
        with writes("a.py=x = 1"):
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            b.wait_for(f"{box}==='在 b.py 里写 y，Claude 写'")
            self.until(lambda: self.ask("look")["jobs"][0]["state"] != "running")
        self.assertIn("n.txt", b.evaluate("document.getElementById('files').innerText"))
        self.assertIn("还没派：在 c.py 里写 z", b.evaluate(reply))
        self.assertTrue(b.evaluate("(()=>{document.getElementById('who').click();return true})()"))
        b.wait_for("document.querySelector('[data-f=rev-none]')?.getAttribute('aria-pressed')==='true'")
        b.call("Page.reload", {})
        b.wait_for(f"document.querySelector('#agents li')&&{reply}.includes('还没派：在 c.py 里写 z')&&{box}==='在 b.py 里写 y，Claude 写'")
        b.evaluate("(()=>{const s=document.getElementById('say');s.value='';s.dispatchEvent(new Event('input'))})()")                 # not this one
        b.wait_for("!!document.querySelector('#reply [data-f=restnext]')")
        self.shot(b, "ask-parts-left")
        b.evaluate("document.querySelector('#reply [data-f=restnext]').click()")
        b.wait_for(f"{box}==='在 c.py 里写 z，Gemini 写'")
        self.assertNotIn("还没派", b.evaluate(reply))
        # to go on with a job: the words join what was begun there, and the file goes along
        b.evaluate("document.querySelector('[data-f=close]')?.click()")
        b.evaluate("document.querySelector('#jobs button, #jobs [role=button]')?.click()")
        b.wait_for("!!document.querySelector('#job [data-f=more], #job [data-f=goon]')")
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        b.evaluate("(()=>{const w=document.getElementById('words');w.value='先前写的';w.dispatchEvent(new Event('input'))})()")
        self.asked(b, "继续昨天那个活，把 x 改成 2")
        b.evaluate("(()=>{const f=window.fetch;window.fetch=async(u,o)=>{const r=await f(u,o);if(!window.busyJob||!u.endsWith('/job'))return r;const out=await r.json();out.data.job.can=[];return new Response(JSON.stringify(out),{status:r.status})};window.busyJob=true})()")
        self.pick(b, 0)
        b.wait_for("document.querySelector('#toast:not([hidden])')?.innerText.includes('现在不能接着做')")        # somebody else goes on with it just now
        self.assertEqual(b.evaluate(box), "继续昨天那个活，把 x 改成 2")
        b.evaluate("window.busyJob=false")
        self.pick(b, 0)
        b.wait_for("document.getElementById('words')?.value==='先前写的\\n把 x 改成 2'")
        self.assertEqual(b.evaluate(box), "")
        self.assertIn("n.txt", b.evaluate("document.getElementById('job').innerText"))
        self.assertEqual(b.evaluate("document.getElementById('files').innerText"), "")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_each_part_goes_to_the_project_that_was_picked_and_no_key_is_kept(self):
        new = self.work.parent / "newproj"
        new.mkdir()
        (new / "AGENTS.md").write_text("x", encoding="utf-8")
        b = self.page()
        box, reply, start = "document.getElementById('say').value", "document.querySelector('#reply').innerText", "!!document.querySelector('#reply [data-f=start]')"
        kept = "(()=>{dispatchEvent(new Event('pagehide'));return sessionStorage.getItem('ccx-chat-left')||''})()"
        b.evaluate("(()=>{const p=document.getElementById('project');p.dispatchEvent(new Event('change'))})()")
        b.evaluate(SAY % "分工做：Codex 在 a.py 里写 x，Claude 写 newproj 的说明，不用审")
        b.wait_for("!!document.querySelector('#reply [data-f=o0]')")
        self.pick(b, 0)
        b.wait_for(start)
        b.wait_for(FREE)
        with writes("a.py=x = 1"):
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            b.wait_for(f"{box}.includes('newproj')")
            self.until(lambda: self.ask("look")["jobs"][0]["state"] != "running")
        b.wait_for(FREE)
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(start)
        self.assertEqual(b.evaluate("document.querySelector('#reply .line b').innerText"), "work")
        # what is left of one sentence stays when another one is divided, and only that one's are taken back with it
        b.evaluate(SAY % "分工做：Codex 写甲，Claude 写乙，Gemini 写丙")
        b.wait_for("!!document.querySelector('#reply [data-f=o0]')")
        self.pick(b, 0)
        b.wait_for(start)
        b.evaluate(SAY % "分工做：Codex 写丁，Claude 写戊")
        b.wait_for(f"!!document.querySelector('#reply [data-f=o0]')&&{reply}.includes('还没派：写乙')")
        self.pick(b, 0)
        b.wait_for(f"{start}&&['写戊','写乙','写丙'].every(x=>{reply}.includes(x))")
        b.evaluate("document.querySelector('#reply [data-f=never]').click()")
        b.wait_for(f"!{start}&&!{reply}.includes('写戊')&&{reply}.includes('还没派：写丙')")
        self.assertEqual(b.evaluate(box), "分工做：Codex 写丁，Claude 写戊")
        self.assertIn("写丙", b.evaluate(kept))
        b.evaluate("document.querySelector('#reply [data-f=restdrop]').click()")
        # a key in it: refused, and taken out of the box it is not kept by way of the other parts or the whole sentence
        b.evaluate(SAY % f"分工做：Codex 写导出，Claude 写说明，都用 {KEY}")
        b.wait_for("!!document.querySelector('#reply [data-f=o0]')")
        self.pick(b, 0)
        b.wait_for("!!document.querySelector('#reply [data-f=notsecret]')")
        b.evaluate(SAY % "写导出，Codex 写")
        b.wait_for(start)
        self.assertNotIn(KEY, b.evaluate(kept))
        b.wait_for(FREE)
        with writes("b.py=y = 1"):
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            b.wait_for(f"{box}.includes('写说明')")                                       # the next part has it too
            self.assertIn(KEY, b.evaluate(box))
            self.assertNotIn(KEY, b.evaluate(kept))
            self.until(lambda: self.ask("look")["jobs"][0]["state"] != "running")
        b.evaluate("(()=>{const s=document.getElementById('say');s.value='';s.dispatchEvent(new Event('input'))})()")
        self.assertNotIn(KEY, b.evaluate(kept))

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_another_job_in_between_changes_nothing_for_the_parts_that_wait(self):
        other = self.work.parent / "other"
        subprocess.run(["git", "clone", "-q", str(self.work), str(other)], check=True, capture_output=True)
        projects.save(self.p, {"projects": [*projects.load(self.p)["projects"], {**projects.load(self.p)["projects"][0], "id": "other", "name": "other", "path": str(other), "paths": [str(other)]}]})
        b = self.page()
        start = "!!document.querySelector('#reply [data-f=start]')"
        line, never = "document.querySelector('#reply .line').innerText", "document.querySelector('#reply [data-f=never]').click()"
        b.evaluate(SAY % "分工做：Codex 写甲，Claude 写乙")
        b.wait_for("!!document.querySelector('#reply [data-f=o0]')")
        self.pick(b, 0)
        b.wait_for(start)
        b.evaluate(SAY % "分工做：Codex 写丁，Claude 写戊")
        b.wait_for("!!document.querySelector('#reply [data-f=o0]')")
        b.evaluate("document.getElementById('who').click()")
        b.wait_for("!!document.querySelector('[data-f=rev-none]')")
        b.evaluate("document.querySelector('[data-f=rev-none]').click()")
        self.pick(b, 0)
        b.wait_for(start)
        wishes = "(()=>{dispatchEvent(new Event('pagehide'));return JSON.parse(sessionStorage.getItem('ccx-chat-left')).queued.map(x=>[x.text.slice(0,2),!!x.pick.no_review])})()"
        self.assertEqual(b.evaluate(wishes), [["写戊", True], ["写乙", False]])
        b.evaluate(never)
        b.wait_for("!" + start)
        self.assertEqual(b.evaluate(wishes), [["写乙", False]])
        # a later part that is put off keeps what was clicked for it
        b.evaluate("(()=>{const s=document.getElementById('say');s.value='';s.dispatchEvent(new Event('input'))})()")
        b.wait_for("!!document.querySelector('#reply [data-f=restnext]')")
        b.evaluate("document.querySelector('#reply [data-f=restnext]').click()")
        b.wait_for(FREE)
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(start)
        self.assertIn("Claude", b.evaluate(line))
        b.evaluate(never)
        b.wait_for("!" + start)
        self.assertIn("写乙", b.evaluate("document.getElementById('say').value"))
        # the page is on "other"; a job in between is sent to "work": the part after it is still for the one it was said in
        b.evaluate(SAY % "分工做：Codex 在 c.py 里写丙，Claude 写己")
        b.wait_for("!!document.querySelector('#reply [data-f=o0]')")
        self.pick(b, 0)
        b.wait_for(start)
        b.evaluate("(()=>{const p=document.getElementById('project');p.value=[...p.options].find(o=>o.innerText==='work').value;p.dispatchEvent(new Event('change'));const s=document.getElementById('say');s.value='Codex 写，不用审。在 d.py 里加上 x';s.dispatchEvent(new Event('input'));document.getElementById('box').requestSubmit()})()")
        b.wait_for(f"{start}&&document.querySelector('#reply .line b').innerText==='work'")
        b.wait_for(FREE)
        with writes("d.py=x = 1"):
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            b.wait_for("document.getElementById('say').value.includes('写己')")
            self.until(lambda: self.ask("look")["jobs"][0]["state"] != "running")
        b.wait_for(FREE)
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(start)
        self.assertEqual(b.evaluate("document.querySelector('#reply .line b').innerText"), "other")

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_later_wipe_and_going_on(self):
        b = self.page()
        text = "document.getElementById('say').value"
        self.assertIn("现在不会定时开工", self.asked(b, "今晚十二点再开始做，给首页加个页脚"))
        self.shot(b, "ask-later")
        self.pick(b, 1)                                                      # leave it
        b.wait_for("!document.querySelector('#reply .card')")
        self.assertEqual((b.evaluate(text), self.runs()), ("今晚十二点再开始做，给首页加个页脚", []))
        self.asked(b, "今晚十二点再开始做，给首页加个页脚")
        self.pick(b, 0)                                                      # now
        b.wait_for("!!document.querySelector('#reply [data-f=start]')")
        self.assertEqual(b.evaluate("document.querySelector('#reply .task').lastChild.textContent"), "给首页加个页脚")
        self.assertIn("真的要删吗", self.asked(b, "把整个项目删掉"))
        self.shot(b, "ask-wipe")
        self.pick(b, 1)
        b.wait_for("!!document.querySelector('#reply [data-f=start]')")
        self.assertEqual(self.runs(), [])                                    # and even then only with a click on Start
        self.assertIn("没找到能接着做的活", self.asked(b, "继续昨天那个活"))
        self.asked(b, "Codex 写，不用审。在 a.py 里加上 x")
        with writes("a.py=x = 1"):
            b.wait_for(FREE)
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            b.wait_for("!!document.querySelector('#job [data-f=accept]')")
        b.evaluate("document.querySelector('[data-f=close]').click()")
        said = self.asked(b, "继续昨天那个活，把 x 改成 2")
        self.assertIn("在 a.py 里加上 x", said)
        self.shot(b, "ask-which")
        self.pick(b, 0)
        b.wait_for("document.getElementById('words')?.value==='把 x 改成 2'")
        self.assertEqual((b.evaluate(text), len(self.runs())), ("", 1))
        self.shot(b, "ask-which-form")
        with writes("a.py=x = 2"):
            b.wait_for(FREE)
            b.evaluate("document.querySelector('[data-f=sendform]').click()")
            self.until(lambda: (self.work / "a.py").read_text() == "x = 2")
            self.until(lambda: self.ask("look")["jobs"][0]["state"] != "running")
        self.assertEqual((len(self.ask("look")["jobs"]), len(self.runs())), (1, 2))              # the same job

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_the_overview_opens_in_a_page_of_its_own(self):
        self.srv._overview = lambda: ui.UI(self.p, None, 7)
        self.addCleanup(lambda: self.srv.beside and self.srv.beside.stop())
        b = self.page()
        b.wait_for("!document.getElementById('over').hidden")
        self.shot(b, "with-overview-button")
        b.call("Runtime.evaluate", {"expression": "document.getElementById('over').click()", "userGesture": True})
        self.until(lambda: self.srv.beside and self.srv.beside.last_beat)     # the page is there, with its key
        self.assertEqual(b.evaluate("location.port"), str(self.srv.port))    # and this one stays
        b.evaluate("(()=>{window.open=()=>null;document.getElementById('over').click()})()")
        b.wait_for("document.querySelector('#toast:not([hidden])')?.innerText.includes('浏览器拦住了')")
