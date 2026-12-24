"""`ccx ui --chat` on real records (docs/chat-page.md): a sentence typed in a browser becomes a job of a fake AI, and what is
clicked there is done. What the page itself does with odd answers: tests/test_chat_page.py."""
import os
import threading
from pathlib import Path

import pytest

from ccx import ui
from ccx.commands.ui import _chat
from test_api_writes import HANGS, Writes, writes
from test_ui_runs import HeadlessBrowser

FREE = "document.getElementById('send').getAttribute('aria-disabled')==='false'"
SAY = "(()=>{const s=document.getElementById('say');s.value='%s';s.dispatchEvent(new Event('input'));document.getElementById('box').requestSubmit()})()"


class TestFromASentenceToAResult(Writes):
    def setUp(self):
        super().setUp()
        self.srv = ui.UI(self.p, chat=True, api=lambda: _chat(self.p, False))
        threading.Thread(target=self.srv.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.httpd.server_close)
        self.addCleanup(self.srv.httpd.shutdown)

    @pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
    def test_said_shown_started_read_taken_and_undone(self):
        b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], Path(self.tmp.name) / "browser")
        self.addCleanup(b.close)
        there = "!!document.querySelector('#job [data-f=%s]')"
        shown = "document.getElementById('job').innerText"

        def click(f, at="#job"):
            b.wait_for(FREE)
            b.evaluate(f"document.querySelector('{at} [data-f={f}]').click()")
        b.call("Page.navigate", {"url": self.srv.url})
        b.wait_for("!!document.querySelector('#agents li') && document.getElementById('project').value!==''")
        b.evaluate("localStorage.setItem('ccx-chat-lang','zh')")
        if b.evaluate("document.documentElement.lang") != "zh-CN":
            b.evaluate("document.getElementById('lang').click()")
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

    def shot(self, b, name):
        if folder := os.environ.get("CHAT_SHOTS"):
            import base64
            (Path(folder) / f"{name}.png").write_bytes(base64.b64decode(b.call("Page.captureScreenshot", {"captureBeyondViewport": True})["data"]))
