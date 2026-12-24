"""`ccx ui --chat` (docs/chat-page.md): what the page may ask for, its made-up data, its words, and one click through in a real
browser. No AI, no hub, no cost. How a sentence is heard: tests/test_hear.py."""
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ccx import chatdesk, chatdesk_sample, cli, ui
from ccx.config import Paths
from test_ui_conv import get, post
from test_ui_runs import HeadlessBrowser

STATIC = Path(ui.__file__).resolve().parent / "ui_static"
WORDS = json.loads((STATIC / "chat-strings.json").read_text(encoding="utf-8"))
API = "/api/v1/"
KEY = "sk-ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789ABCD"


# -- what gets through to the interface behind the page

class Source:
    def __init__(self):
        self.asked = []

    def call(self, name, asked):
        self.asked.append((name, asked))
        return {"version": 1, "ok": True, "data": {}}


def test_a_call_goes_through_as_it_is():
    src = Source()
    ask = {"text": "fix it", "wish": {"to": {"agent": "codex"}}, "open": "p-1", "lang": "zh"}
    assert chatdesk.Page(src).call("plan", ask)["ok"] and src.asked == [("plan", ask)]


def test_what_looks_like_a_key_is_refused_until_the_person_says_it_is_none():
    src = Source()
    page = chatdesk.Page(src)
    for name, ask in (("plan", {"text": f"log in with {KEY}"}), ("plan", {"text": "x", "wish": {"task": KEY}}), ("go_on", {"job": "a", "seen": "r1", "say": KEY}),
                      ("answer", {"need": "a", "say": KEY}), ("plan", {"text": "curl -u admin:hunter2pass https://example.com"})):
        assert page.call(name, ask)["error"]["code"] == "secret" and not src.asked
    assert page.call("plan", {"text": KEY, "not_secret": True})["ok"] and src.asked == [("plan", {"text": KEY})]


@pytest.mark.parametrize("name, ask", [
    ("delete", {}), ("text", {}), ("_seed", {}), ("plan", {"text": 5}), ("plan", {"text": "x" * (chatdesk.TEXT_MAX + 1)}), ("plan", {"text": "x", "wish": {"task": 5}}),
    ("plan", {"text": "x", "open": "p" * 301}), ("plan", {"text": "x", "wish": {"to": {"agent": "a" * 301}}}), ("plan", {"text": "x", "wish": [[[[[["a"]]]]]]}),
    ("plan", {"text": "x", "not_secret": "yes"}),
])
def test_an_odd_call_never_reaches_it(name, ask):
    src = Source()
    assert chatdesk.Page(src).call(name, ask)["ok"] is False and not src.asked


# -- the made-up data

class Demo:
    """The page's side of the calls, on a clock of its own. Where the specification of the interface is there, each question
    and each answer has to fit it."""
    def __init__(self):
        self.now, self.n = 1000.0, 0
        self.page = chatdesk.Page(chatdesk_sample.Sample(now=lambda: self.now))
        try:
            from ccx import apispec
        except ImportError:
            apispec = None
        self.spec = apispec and (apispec, apispec.load())

    def __call__(self, name, **asked):
        if name in ("start", "go_on", "stop", "accept", "undo", "answer") and "request_id" not in asked:
            self.n += 1
            asked["request_id"] = f"w-{self.n}"
        out = self.page.call(name, asked)
        if self.spec:
            rules, spec = self.spec
            assert rules.answer_faults(spec, name, out) == []
            assert not out["ok"] or rules.asked_faults(spec, name, asked) == []
        return out["data"] if out["ok"] else out["error"]["code"]

    def row(self, job):
        return self("job", id=job)["job"]


def test_a_plan_starts_nothing_and_a_start_takes_it_once():
    demo = Demo()
    plan = demo("plan", text="修好导出按钮，Codex 写，Claude 审", open="p-shop")["plan"]
    assert (plan["by"]["agent"], plan["reviewer"]["agent"], plan["pieces"], plan["can_undo"]) == ("codex", "claude", [], "yes")
    before = len(demo("look")["jobs"])
    assert demo("start", plan="made-up") == "changed"
    job = demo("start", plan=plan["id"], request_id="one")["done"]["job"]["id"]
    assert demo("start", plan=plan["id"], request_id="one")["done"]["job"]["id"] == job          # sent again: the same job
    assert demo("start", plan=plan["id"]) == "changed" and len(demo("look")["jobs"]) == before + 1
    late = demo("plan", text="改首页", open="p-shop")["plan"]["id"]
    demo.now += chatdesk_sample.PLAN_TTL_S
    assert demo("start", plan=late) == "changed"


def test_a_made_up_job_goes_through_its_life():
    demo = Demo()
    job = demo("start", plan=demo("plan", text="修好导出按钮，Codex 写，Claude 审", open="p-shop")["plan"]["id"])["done"]["job"]["id"]
    seen = []
    for _ in range(30):
        row = demo.row(job)
        seen += [] if row["lane"] in seen else [row["lane"]]
        demo.now += 1
    assert seen == ["doing", "reviewing", "ended"] and row["proof"] == "checked" and demo("job", id=job)["reviewer_said"]

    def act(name, **more):
        return demo(name, job=job, seen=demo.row(job)["rev"], **more)
    old = demo.row(job)["rev"]
    confirm = act("undo")["done"]
    assert confirm["did"] is False and not demo.row(job).get("undone")                 # not done before it is confirmed
    token = confirm["confirm"]["token"]
    assert demo("confirm", token=token)["done"]["confirm"]["state"] == "asked"
    demo.now += 3
    assert demo("confirm", token=token)["done"]["did"] is True and demo.row(job)["undone"] is True
    assert demo("accept", job=job, seen=old, ok=True) == "changed"                     # not what was looked at
    act("undo", back=True)
    assert "undone" not in demo.row(job)
    act("go_on", say="再加一个测试")
    assert demo.row(job)["lane"] == "doing"
    assert demo("stop", job=job)["stopped"] == [job] and demo.row(job)["state"] == "stopped"
    act("go_on")
    assert job in demo("stop", all=True)["stopped"] and not [r for r in demo("look")["jobs"] if r["state"] == "running"]
    assert demo("stop") == "bad request"                                              # nothing named is not everything


def test_a_question_is_answered_with_what_came_back():
    demo = Demo()
    text = "Codex 或者 Claude 都行，修导出按钮"
    first = demo("plan", text=text)
    assert "plan" not in first
    second = demo("plan", text=text, wish=first["wish"], picked="do:codex")
    assert "plan" not in second and [o["key"] for o in second["ask"]["options"]] == ["p-shop", "p-docs", "p-photos"]        # which project, next
    third = demo("plan", text=text, wish=second["wish"], picked="p-docs")
    assert (third["project"], third["plan"]["by"]["agent"]) == ("p-docs", "codex")
    assert demo("plan", text=text, wish=first["wish"], picked="rm -rf") == "bad request"
    assert demo("plan", text="让 Kimi 写", wish={}, picked="any", open="p-shop")["ask"]["options"] == []           # still nothing said to do


def test_the_doer_is_never_made_its_own_reviewer():
    demo = Demo()
    got = demo("plan", text="改登录，Codex 写，Claude 审", open="p-shop")
    got = demo("plan", text="x", open="p-shop", wish={**got["wish"], "to": {"agent": "claude"}})
    assert "plan" not in got and "review:codex" in [o["key"] for o in got["ask"]["options"]]


def test_the_text_names_the_project_unless_one_was_picked():
    demo = Demo()
    assert demo("plan", text="修 docs-site 的首页", open="p-shop")["project"] == "p-docs"
    assert demo("plan", text="修 docs-site 的首页", project="p-shop")["project"] == "p-shop"


def test_a_split_that_is_not_worth_it_is_said_and_done_only_when_insisted_on():
    demo = Demo()
    first = demo("plan", text="分工做：改个错别字", open="p-shop")
    assert first["plan"]["pieces"] == [] and "not worth splitting" in first["plan"]["notes"]
    again = demo("plan", text="x", open="p-shop", wish={**first["wish"], "insist": True})
    assert len(again["plan"]["pieces"]) == 2 and all(p["by"] and p["must_not_touch"] and p["done_when"] for p in again["plan"]["pieces"])


def test_what_changed_since_is_told_once():
    demo = Demo()
    upto = demo("look")["upto"]
    assert demo("changes", since=upto)["jobs"] == []
    demo("stop", job="s2")
    news = demo("changes", since=upto)
    assert [r["id"] for r in news["jobs"]] == ["s2"] and news["again"] and demo("changes", since=news["upto"])["jobs"] == []


# -- the server

@pytest.fixture
def served(tmp_path):
    srv = ui.UI(Paths(tmp_path / "their-hub"), None, chat=chatdesk.Page(chatdesk_sample.Sample()))
    threading.Thread(target=srv.serve, daemon=True).start()
    yield srv
    srv.stop()
    assert not (tmp_path / "their-hub").exists()                                 # made-up data leaves the person's records alone


def test_the_page_answers_behind_the_same_checks_as_the_others(served, capsys):
    code, out = post(served, API + "look", {"lang": "zh"})
    assert code == 200 and out["ok"] and out["made_up"] is True
    assert get(served, API + "look")[0] == 404 and get(served, "/api/data")[0] == 404
    plan = post(served, API + "plan", {"text": "修好导出按钮", "open": "p-shop"})[1]["data"]["plan"]["id"]
    ask = {"plan": plan, "request_id": "w"}
    for origin in ("https://example.com", "null"):
        assert post(served, API + "start", ask, origin=origin)[0] == 403
    for raw in (b"[1]", b"{", b""):
        assert post(served, API + "start", None, raw=raw)[0] == 400
    assert post(served, "/api/act/prepare", {})[0] == 404                  # the other pages' buttons are not here
    assert post(served, API + "start", ask)[1]["ok"] is True

    def boom(*_):
        raise KeyError("a record nobody expected")
    served.chat.api.call = boom
    assert post(served, API + "look", {})[0] == 500
    assert "KeyError" in capsys.readouterr().err                           # said in the window, and the server goes on


def test_the_command_is_off_by_default_and_says_what_it_needs(capsys):
    a = cli.build_parser().parse_args(["ui"])
    assert a.chat is False
    for argv, said in ((["--chat"], "--demo"), (["--chat", "--demo", "--workbench"], "live page"), (["--chat", "--changes"], "live page")):
        assert cli.main(["ui", *argv]) == 2
        assert said in capsys.readouterr().err


# -- its words, and that it can be served from elsewhere later

def test_both_languages_have_every_word_the_page_asks_for():
    js = (STATIC / "chat.js").read_text(encoding="utf-8")
    assert WORDS["zh"].keys() == WORDS["en"].keys()
    asked = set(re.findall(r'\bt\("(\w+)"[,)]', js))
    assert len(asked) > 40 and asked <= WORDS["en"].keys(), asked - WORDS["en"].keys()
    for made in ("e_", "rev_", "rev_none_", "no_rev_", "why_", "proof_", "state_", "taken_", "c_", "g_", "n_"):
        assert any(k.startswith(made) for k in WORDS["en"]), made
    for k in WORDS["en"]:
        assert set(re.findall(r"\{\w+\}", WORDS["en"][k])) == set(re.findall(r"\{\w+\}", WORDS["zh"][k])), k


def test_the_page_never_names_this_machine_and_sets_no_html():
    for name in ("chat.js", "chat.html", "chat.css"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert not re.search(r"127\.0\.0\.1|localhost|https?://", text), name
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(", text), name


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_said_planned_started_and_stopped_in_a_browser_at_phone_width(served, tmp_path):
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Emulation.setDeviceMetricsOverride", {"width": 360, "height": 780, "deviceScaleFactor": 1, "mobile": True})
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('.item')")
        b.evaluate("localStorage.setItem('ccx-chat-lang','en')")
        if b.evaluate("document.documentElement.lang") != "en":
            b.evaluate("document.getElementById('lang').click()")
        assert not re.search("[\u4e00-\u9fff]", b.evaluate("document.querySelector('main').innerText"))
        fits = "document.documentElement.scrollWidth <= innerWidth"
        assert b.evaluate(fits)
        b.evaluate("(()=>{const s=document.getElementById('say');s.value='Fix the export button, Codex writes, Claude reviews. "
                   "<img src=x onerror=window.bad=1>';document.getElementById('box').requestSubmit()})()")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        line = b.evaluate("document.querySelector('#reply .line').innerText")
        assert "Codex" in line and "Claude" in line and b.evaluate(fits)
        b.evaluate("document.querySelector('[data-f=start]').click()")
        b.wait_for("!!document.querySelector('#job .way')")
        assert "<img" in b.evaluate("document.querySelector('#job h2').innerText") and b.evaluate("window.bad === undefined")
        assert b.evaluate(fits)
        b.evaluate("document.querySelector('#job [data-f=stop]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=goon]')")
        # an answer for a text that was changed meanwhile is dropped; what is written in a form outlives a redraw
        b.evaluate("(()=>{const f=window.fetch;window.fetch=async(u,o)=>{const r=await f(u,o);if(u.endsWith('/plan')){await new Promise(d=>setTimeout(d,400));window.late=1}return r};"
                   "document.querySelector('[data-f=close]').click();const s=document.getElementById('say');s.value='Codex, fix it';document.getElementById('box').requestSubmit();"
                   "s.value='something else';s.dispatchEvent(new Event('input'))})()")
        b.wait_for("window.late===1")
        assert b.evaluate("document.querySelector('#reply').innerText") == ""
        b.evaluate("document.querySelector('[data-f=s4]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        b.evaluate("(()=>{document.querySelector('#job [data-f=more]').click();const w=document.getElementById('words');w.value='half a sen';w.dispatchEvent(new Event('input'));window.box=w;"
                   "document.querySelector('[data-f=stopall]')?.click()})()")
        b.wait_for("!document.querySelector('[data-f=stopall]')")
        assert b.evaluate("document.getElementById('words')===window.box && window.box.value") == "half a sen"
    finally:
        b.close()


def test_the_real_command_serves_it(tmp_path):
    env = {**os.environ, "CCX_HUB": str(tmp_path / "their-hub"), "PYTHONUTF8": "1"}
    p = subprocess.Popen([sys.executable, str(Path(ui.__file__).parents[1] / "ccx.py"), "ui", "--chat", "--demo", "--no-open"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8")
    try:
        assert re.match(r"ccx ui: http://127\.0\.0\.1:\d+/", p.stdout.readline())
    finally:
        p.kill()
        p.wait()
        p.stdout.close()
    assert not (tmp_path / "their-hub").exists()
