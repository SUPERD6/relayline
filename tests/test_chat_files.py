"""Files given to the chat page of `ccx ui --chat` (ccx/chatdesk_files.py): what is taken, where it is put, and that every AI that
works on the job is told the same place. Pasted and dropped in a browser: tests/test_chat_real.py."""
import http.client
import json
import os
import subprocess
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import chatdesk, chatdesk_files, chatdesk_sample
from ccx.api import Api, Caller
from ccx.chatdesk_files import Files, Trouble
from test_api_starts import recorded
from test_api_writes import Writes, writes
from test_chat_page import KEY, served  # noqa: F401 - a fixture
from test_ui_runs import HeadlessBrowser

PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR made up"


def test_names_from_elsewhere_stay_inside_the_folder():
    files = Files()
    for name, end in (("image.png", "-image.png"), ("../../a b.txt", "-a-b.txt"), ("C:\\x\\报错 图.png", "-报错-图.png"), ("..", "-"), ("", "-"), (".env", "-env"), ("a" * 300 + ".md", "a.md")):
        ident = files.take(name, b"some text")
        (path, _), = files.places([ident], "/p")
        assert path.parent == Path("/p/.ccx/attached") and path.name.endswith(end) and len(path.name) < 90, path


def test_a_text_with_a_key_is_taken_only_after_a_yes_and_a_picture_is_not_read():
    files = Files()
    with pytest.raises(Trouble) as no:
        files.take("notes.txt", f"token {KEY}".encode())
    assert no.value.code == "secret" and not files.kept
    assert files.take("notes.txt", f"token {KEY}".encode(), sure=True) and files.take("a.png", PNG)
    for wide in ("utf-16", "utf-16-be"):                                  # as Windows PowerShell writes a file
        with pytest.raises(Trouble):
            files.take("env.txt", ("\ufeff" if wide == "utf-16-be" else "").encode(wide) + f"token {KEY}".encode(wide))
    for data in (b"", b"x" * (chatdesk_files.FILE_MAX + 1)):
        with pytest.raises(Trouble):
            files.take("a", data)


def test_the_oldest_go_first_when_too_much_waits(monkeypatch):
    monkeypatch.setattr(chatdesk_files, "KEPT_MAX", 10)
    files = Files()
    first, second = files.take("a", b"1234567"), files.take("b", b"7654321")
    assert files.places([second], None)
    with pytest.raises(Trouble):
        files.places([first], None)


def test_two_of_the_same_name_are_both_there(tmp_path):
    files = Files()
    files.put(files.places([files.take("image.png", PNG), files.take("image.png", PNG + b"2")], str(tmp_path)))
    assert {p.read_bytes() for p in (tmp_path / ".ccx" / "attached").glob("*.png")} == {PNG, PNG + b"2"}


def test_a_link_out_of_the_project_is_not_followed(tmp_path):
    files, out = Files(), tmp_path / "out"
    out.mkdir()
    (tmp_path / "p").mkdir()
    try:
        (tmp_path / "p" / ".ccx").symlink_to(out, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    with pytest.raises(Trouble):
        files.put(files.places([files.take("a", b"x")], str(tmp_path / "p")))
    assert not list(out.iterdir())


def test_the_made_up_page_shows_it_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    page = chatdesk.Page(chatdesk_sample.Sample())
    ident = page.attach({"name": "a.png"}, PNG)["data"]["id"]
    plan = page.call("plan", {"trial": True, "text": "fix the button", "project": "p-shop", "attached": [ident]})
    assert plan["data"]["wish"]["task"] == "fix the button"
    done = page.call("start", {"trial": True, "plan": plan["data"]["plan"]["id"], "request_id": "1"})["data"]["done"]
    assert ".ccx" in page.call("job", {"trial": True, "id": done["job"]["id"]})["data"]["asked"] and not (tmp_path / ".ccx").exists()
    for bad, code in (("x", "bad_request"), ([1], "bad_request"), (["gone"], "files_gone")):
        assert page.call("plan", {"trial": True, "text": "fix", "project": "p-shop", "attached": bad})["error"]["code"] == code


def send(srv, data, query="name=a.png", origin="same", token=None, to="attach", kind="application/octet-stream"):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    own = f"http://127.0.0.1:{srv.port}"
    c.request("POST", f"/api/{to}?" + query, body=data, headers={"X-CCX-Token": token or srv.token, "Origin": own if origin == "same" else origin, "Content-Type": kind})
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"{}")


def test_only_the_page_itself_can_hand_one_in(served, monkeypatch):  # noqa: F811
    assert send(served, PNG)[1]["data"]["id"]
    assert send(served, PNG, origin="https://example.com")[0] == 403 and send(served, PNG, token="no")[0] == 403
    assert send(served, KEY.encode(), "name=k&lang=zh")[1]["error"] == {"code": "secret", "say": chatdesk_files.SAID["secret"]["zh"]}
    assert send(served, KEY.encode(), "name=k&not_secret=1")[1]["ok"]
    with monkeypatch.context() as away:
        away.setattr("ccx.ui.hub_away", lambda p: "/drive/hub is not there")
        gone = {"code": "cannot", "say": "/drive/hub is not there"}
        assert send(served, PNG)[1]["error"] == gone
        away.setattr(served.api, "call", None)                                  # it is not asked, so nothing is written
        away.setattr(served, "_person_gate", None)
        assert send(served, b'{"trial": true, "plan": "p1"}', to="v1/start", kind="application/json")[1]["error"] == gone
        away.setattr(served, "made_up", True)
        assert send(served, PNG)[1]["ok"]
    monkeypatch.setattr(chatdesk_files, "FILE_MAX", 3)
    assert send(served, PNG)[0] == 413 and send(served, b"")[0] == 413


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_files_that_were_not_sent_are_there_after_a_reload(served, tmp_path):  # noqa: F811
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
    ready = "window.old===undefined && !!document.querySelector('#agents li') && document.getElementById('project').value!==''"
    free = "document.getElementById('send').getAttribute('aria-disabled')==='false'"
    give = "(()=>{const d=new DataTransfer();d.items.add(new File(['text %s'],'%s'));document.body.dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))})()"
    files, toast = "document.getElementById('files').innerText", "document.getElementById('toast').innerText"
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for(ready)
        b.evaluate("document.documentElement.lang==='en' || document.getElementById('lang').click()")
        b.evaluate("document.getElementById('say').value='fix the button'")
        b.evaluate(give % ("a", "a.txt"))
        b.wait_for("document.querySelectorAll('#files li').length===1 && !document.querySelector('#files .wait')")
        b.evaluate("window.fetch=()=>new Promise(()=>{})")                                             # b.txt never arrives
        b.evaluate(give % ("b", "b.txt"))
        b.evaluate("window.old=1;location.reload()")
        b.wait_for(f"{ready} && document.querySelectorAll('#files li').length===1")
        assert "a.txt" in b.evaluate(files) and "b.txt did not come along" in b.evaluate(toast)
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {free}")
        # ccx was started anew meanwhile, or let go of it: the page has only its name, and says so
        served.api.files.kept.clear()
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(f"({toast}).includes('a.txt did not come along') && {free}")
        assert b.evaluate(files) == "" and b.evaluate("document.getElementById('say').value") == "fix the button"
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_plan_made_with_other_files_does_not_start(served, tmp_path):  # noqa: F811
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('#agents li') && document.getElementById('project').value!==''")
        b.evaluate("""window.real=fetch;window.sent=[];window.down=false;window.fetch=(u,o)=>{if(u.startsWith('/api/v1/')&&/plan|start/.test(u)){sent.push([u.slice(8),JSON.parse(o.body).attached?.length||0]);if(down)return Promise.reject(new Error('down'))}return real(u,o)};
            window.give=n=>{const d=new DataTransfer();d.items.add(new File(['text '+n],n));document.body.dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))};
            document.getElementById('say').value='fix the button';give('a.txt');give('b.txt')""")
        b.wait_for("document.querySelectorAll('#files li').length===2 && !document.querySelector('#files .wait')")
        b.evaluate("document.getElementById('box').requestSubmit()")
        free = "document.getElementById('send').getAttribute('aria-disabled')==='false'"
        b.wait_for("!!document.querySelector('[data-f=start]') && " + free)
        b.evaluate("down=true;document.querySelector('#files [data-f=drop0]').click()")               # planned again, and no answer comes
        b.wait_for("sent.length===2 && " + free)
        b.evaluate("document.querySelector('[data-f=start]').click()")
        b.wait_for("sent.length===3 && " + free)
        b.evaluate("down=false;document.querySelector('[data-f=start]').click()")
        b.wait_for("sent.length===4 && " + free)
        assert b.evaluate("sent") == [["plan", 2], ["plan", 1], ["plan", 1], ["plan", 1]]
        assert b.evaluate("!document.getElementById('toast').hidden")                                  # and says why it is another one
        # nor one for another project than the one that is picked by now
        b.evaluate("down=true;const p=document.getElementById('project');p.value=[...p.options].find(o=>o.value!==p.value).value;p.dispatchEvent(new Event('change'))")
        b.wait_for("sent.length===5 && " + free)
        b.evaluate("down=false;document.querySelector('[data-f=start]').click()")
        b.wait_for("sent.length===6 && " + free)
        assert b.evaluate("sent[5][0]") == "plan" and b.evaluate("document.querySelector('#reply .line').innerText.includes(document.getElementById('project').selectedOptions[0].text)")
        # picked while a start was on its way that came to nothing
        b.evaluate("down=true;document.querySelector('[data-f=start]').click();p2=document.getElementById('project');p2.value=[...p2.options].find(o=>o.value!==p2.value).value;p2.dispatchEvent(new Event('change'))")
        b.wait_for("sent.length===7 && " + free)
        b.evaluate("down=false;document.querySelector('[data-f=start]').click()")
        b.wait_for("sent.length===8 && " + free)
        assert b.evaluate("[sent[6][0],sent[7][0]]") == ["start", "plan"]
        # one that ccx no longer has is sent again
        served.api.files.kept.clear()
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for("sent.length===10 && " + free)
        assert served.api.files.kept
        b.evaluate("document.querySelector('[data-f=start]').click();give('late.txt')")                # not part of what starts: it stays in the box
        b.wait_for("!document.getElementById('job').hidden && sent.length===11 && document.querySelectorAll('#files li').length===1")
        assert "late.txt" in b.evaluate("document.getElementById('files').innerText")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_files_sent_once_more_are_only_those_and_a_key_is_still_asked_about(served, tmp_path):  # noqa: F811
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
    kept = served.api.files.kept
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('#agents li') && document.getElementById('project').value!==''")
        b.evaluate("""window.real=fetch;window.hold=0;window.ups=[];window.fetch=async(u,o)=>{if(u.startsWith('/api/attach'))ups.push(u.includes('not_secret'));if(u.includes('late'))await new Promise(d=>setTimeout(d,1200));if(hold&&/plan|answer/.test(u))await new Promise(d=>setTimeout(d,hold));return real(u,o)};
            window.give=(n,x,to)=>{const d=new DataTransfer();d.items.add(new File([x||'text '+n],n));(to||document.body).dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))};
            document.getElementById('say').value='fix the button';give('a.txt')""")
        free = "document.getElementById('send').getAttribute('aria-disabled')==='false'"
        ready = "!!document.querySelector('[data-f=start]') && !document.querySelector('#files .wait') && " + free
        b.wait_for("document.querySelectorAll('#files li').length===1 && !document.querySelector('#files .wait')")
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(ready)
        # "tell me first" asks for a plan too
        kept.clear()
        b.evaluate("document.querySelector('[data-f=first]').click()")
        b.wait_for("ups.length===2 && " + ready)
        assert len(kept) == 1
        # a file with a key comes while the answer is on its way that says ccx no longer has the first one: it is still asked about
        kept.clear()
        b.evaluate("hold=600;document.getElementById('box').requestSubmit();give('env.txt'," + json.dumps(KEY) + ")")
        b.wait_for("!!document.querySelector('#files [data-f=sure1]')")
        b.wait_for("ups.length===4 && " + free)
        assert b.evaluate("ups.includes(true)") is False and [n.partition("-")[2] for n, _ in kept.values()] == ["a.txt"]
        assert b.evaluate("!!document.querySelector('#files [data-f=sure1]')")
        # once the person said it holds none, that counts when it is sent once more
        b.evaluate("hold=0;document.querySelector('#files [data-f=sure1]').click()")
        b.wait_for("ups.length===5 && !document.querySelector('#files .warm') && " + ready)
        kept.clear()
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for("ups.length===7 && " + ready)
        assert b.evaluate("ups.slice(5).sort().join()") == "false,true" and len(kept) == 2
        # what comes too late for an answer is kept under "say more": the question is gone
        b.evaluate("document.querySelector('[data-f=s1]').click()")
        b.wait_for("!!document.querySelector('#job [data-f^=own]')")
        b.evaluate("document.querySelector('#job [data-f^=own]').click();hold=300;(()=>{const w=document.getElementById('words');w.value='the left one';w.dispatchEvent(new Event('input'));"
                   "document.querySelector('#job [data-f=sendform]').click();w.value+=', and bigger';w.dispatchEvent(new Event('input'));give('late.txt','',w)})()")
        b.wait_for("!document.getElementById('words') && " + free)
        said = b.evaluate("document.getElementById('toast').innerText")
        assert "kept" in said or "先留着" in said
        b.evaluate("document.querySelector('#job [data-f=stop]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        assert b.evaluate("document.getElementById('words').value") == ", and bigger" and "late.txt" in b.evaluate("document.getElementById('formFiles').innerText")
        b.wait_for("!document.querySelector('#formFiles .wait')")                   # it was still being sent when it was moved
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_when_a_quota_is_used_up_is_said_only_when_it_will_be(served, tmp_path):  # noqa: F811
    real, now = served.api.call, time.time()

    def call(name, asked):                                                   # half of five hours has passed
        out = real(name, asked)
        for a, left in zip(out.get("data", {}).get("agents", []), (20, 80, 0)):
            a["quota"] = [{"minutes": 300, "left_pct": left, "resets_at": now + 9000, "old": False, "models": "Pro"}, {"minutes": 300, "left_pct": left, "resets_at": now + 9000, "old": False}][left == 80:]
        return out
    served.api.call = call
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("document.querySelectorAll('#agents li').length===3")
        assert b.evaluate("[...document.querySelectorAll('#agents li')].map(x=>(x.innerText.match(/At this pace|照这个速度/g)||[]).length)") == [2, 0, 0]
    finally:
        b.close()


class TestTheAIs(Writes):
    def setUp(self):
        super().setUp()
        self.page = chatdesk.Page(Api(self.p).at(Caller("person")))
        self.log = Path(self.tmp.name) / "log"
        self.enterContext(mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}))

    def go(self, name, **asked):
        out = recorded(lambda: self.page.call(name, {"trial": True, "lang": "en", **asked}))
        self.assertTrue(out["ok"], out)
        return out["data"]

    def give(self, name, data):
        return self.page.attach({"name": name}, data)["data"]["id"]

    def told(self, agent):
        return [x["prompt"] for x in map(json.loads, self.log.read_text(encoding="utf-8").splitlines()) if x["agent"] == agent]

    def test_whoever_takes_over_is_told_the_same_place(self):
        shot = self.give("shot.png", PNG)
        plan = self.go("plan", text="add x to a.py, codex writes, no review", attached=[shot])
        self.assertNotIn("attached", plan["wish"]["task"])
        folder = self.work.resolve() / ".ccx" / "attached"                   # as the task names it: no short Windows names
        self.assertFalse(folder.exists())                                    # a plan changes nothing
        with writes():
            job = self.go("start", plan=plan["plan"]["id"], request_id="1")["done"]["job"]
            row = self.ended(job["id"])
        place, = folder.glob("*-shot.png")
        self.assertEqual(place.read_bytes(), PNG)
        self.assertIn(str(place), self.told("codex")[-1])
        note = self.give("note.txt", b"make it 4")
        with writes("a.py=x = 4"):
            self.go("go_on", job=row["id"], seen=row["rev"], say="as in the note", to={"agent": "claude"}, attached=[note], request_id="2")
            self.assertEqual(self.ended(row["id"])["by"]["agent"], "claude")
        said = self.told("claude")[-1]
        self.assertTrue(str(place) in said and str(next(folder.glob("*-note.txt"))) in said, said)
        seen = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=self.work, capture_output=True, text=True, check=True).stdout
        self.assertNotIn("attached", seen)

    def test_a_model_kept_as_typed_is_asked_about_once(self):
        ident = self.give("a.png", PNG)
        ask = dict(text="add x to a.py", project=self.go("look")["projects"][0]["id"], attached=[ident], wish={"to": {"agent": "codex", "model": "of-tomorrow"}})
        first = self.go("plan", **ask)
        self.assertIn("as_typed", [o["key"] for o in first["ask"]["options"]])
        self.assertEqual(self.go("plan", **{**ask, "wish": first["wish"], "picked": "as_typed"})["plan"]["by"]["model"], "of-tomorrow")


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_is_left_and_what_it_may_cost(served, tmp_path):  # noqa: F811
    real, costs = served.api.call, {"why_cost": "earlier", "cost": {"usd": .1}, "cost_low": .05, "cost_high": .3, "cost_runs": 12}

    def call(name, asked):
        out = real(name, asked)
        for a in out.get("data", {}).get("agents", []):                       # a quota for each group of models, as Antigravity has
            for q in a["quota"]:
                q["models"] = "gemini"
            if a["agent"] == "codex":
                a.pop("left_pct")
        if name == "plan":
            out["data"]["plan"] = {**{k: v for k, v in out["data"]["plan"].items() if not k.startswith("cost")}, **costs}
        return out
    served.api.call = call
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "browser")
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("document.querySelectorAll('#agents li').length===3")
        assert b.evaluate("[...document.querySelectorAll('#agents .name span:last-child')].map(x=>x.textContent)") in (
            ["64% left", "quota unknown", "none left"], ["剩 64%", "额度说不准", "用完了"])
        for more, said in (({}, "$0.05"), ({"why_cost": "no_price", "cost": {}, "cost_low": None}, "price|单价"), ({"why_cost": "too_few"}, "too few|太少")):
            costs.update(more)
            b.evaluate("(()=>{const s=document.getElementById('say');s.value='fix the footer, Claude does it';s.dispatchEvent(new Event('input'));"
                       "document.getElementById('box').requestSubmit()})()")
            b.wait_for(f"/{said.replace('$', '[$]')}/.test(document.getElementById('reply').innerText)")
    finally:
        b.close()
