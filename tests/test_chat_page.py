"""`ccx ui --chat` (docs/chat-page.md): what a sentence is heard as, the page's requests, its words, and one click through
in a real browser. Made-up data only: no AI, no hub, no cost."""
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ccx import chatdesk, chatdesk_sample, cli, ui
from ccx.chatdesk_hear import hear
from ccx.config import Paths
from test_ui_conv import get, post
from test_ui_runs import HeadlessBrowser

STATIC = Path(ui.__file__).resolve().parent / "ui_static"
WORDS = json.loads((STATIC / "chat-strings.json").read_text(encoding="utf-8"))
API = "/api/chat-page"
KEY = "sk-ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789ABCD"


# -- hearing: only what the sentence says, never a guess

@pytest.mark.parametrize("text, heard", [
    ("给登录页加一个记住我的勾选框，Codex 写 Claude 审", {"to": "codex", "reviewer": "claude"}),
    ("Codex 写，Claude 审，给登录页加记住我", {"to": "codex", "reviewer": "claude"}),
    ("用 Codex 给设置页加深色模式，写完给 Claude 看看", {"to": "codex", "reviewer": "claude"}),
    ("支付这块让 codex 干，干完了 claude 过一遍", {"to": "codex", "reviewer": "claude"}),
    ("Gemini 做，Codex 检查，改导航栏颜色", {"to": "antigravity", "reviewer": "codex"}),
    ("把 Claude 换成 Codex 来做这个导出功能", {"to": "codex"}),
    ("Have Codex fix the login bug and let Claude review it", {"to": "codex", "reviewer": "claude"}),
    ("Fix the export button. Codex writes, Claude reviews.", {"to": "codex", "reviewer": "claude"}),
    ("use opus to refactor the parser, no review", {"to": "claude", "model": "opus", "reviewer": "none"}),
    ("别用 Codex，把 README 翻成英文", {"not": ["codex"]}),
    ("don't use Codex, rewrite the readme", {"not": ["codex"]}),
    ("分工做：把支付模块换成新接口", {"split": True}),
    ("这次要快，修一下首页报错", {"pace": "fast"}),
    ("把首页加载弄快一点", {}),                                       # fast is the task here
    ("修一下 Codex 的日志解析", {}),                                  # a name inside the task is not who does it
    ("给 Claude 适配器加个超时", {}),
    ("看看 codex_log.py 为什么报错", {}),
    ("先说说你打算怎么改结算页", {"tell_first": True}),
])
def test_a_sentence_is_heard_as_it_was_meant(text, heard):
    got = hear(text)
    empty = {"to": None, "model": None, "reviewer": None, "not": [], "split": None, "pace": None, "tell_first": False, "ask": None}
    assert {k: got[k] or empty[k] for k in empty} == {**empty, **heard}


@pytest.mark.parametrize("text, about", [
    ("Codex 或者 Claude 都行，修导出按钮", "who"),
    ("Claude 来写 Claude 审，修登录", "same"),
    ("让 Kimi 写个脚本", "unknown"),
    ("让 Codex 写，Claude 审", "task"),
])
def test_what_is_not_clear_is_asked_back(text, about):
    page = chatdesk.Page(chatdesk_sample.Sample())
    out = page.post(API + "/plan", {"text": text, "project": "shop-api"})
    assert (out["kind"], out["about"]) == ("ask", about) and "nonce" not in out and not page.plans


# -- the page's requests, on a source that writes down what it is asked

class Source:
    def __init__(self):
        self.asked = []

    def overview(self):
        return {"jobs": []}

    def job(self, job_id):
        raise LookupError(job_id)

    def plan(self, text, project, want):
        self.asked.append(("plan", text, project, want))
        return {"kind": "plan", "text": text}

    def start(self, plan, tell_first):
        self.asked.append(("start", plan["text"], tell_first))
        return {"id": "n1"}

    def act(self, *what):
        self.asked.append(("act", *what))
        return {"ok": True}


def _bad(call, *args):
    with pytest.raises(chatdesk.Bad) as e:
        call(*args)
    return e.value.code


def test_a_start_takes_only_a_plan_that_was_shown_and_takes_it_once():
    clock = [1000.0]
    src = Source()
    page = chatdesk.Page(src, now=lambda: clock[0])
    nonce = page.post(API + "/plan", {"text": "修好导出按钮", "project": "a"})["nonce"]
    assert [a[0] for a in src.asked] == ["plan"]                          # a plan starts nothing
    assert _bad(page.post, API + "/start", {"nonce": "made-up"}) == "plan_gone"
    assert page.post(API + "/start", {"nonce": nonce}) == {"id": "n1"} and src.asked[-1] == ("start", "修好导出按钮", False)
    assert _bad(page.post, API + "/start", {"nonce": nonce}) == "plan_gone"          # a double click is one job
    late = page.post(API + "/plan", {"text": "x"})["nonce"]
    clock[0] += chatdesk.PLAN_TTL_S
    assert _bad(page.post, API + "/start", {"nonce": late}) == "plan_gone"
    assert [a[0] for a in src.asked].count("start") == 1


def test_what_was_clicked_wins_over_the_sentence():
    src = Source()
    page = chatdesk.Page(src)

    def want(text, **pick):
        page.post(API + "/plan", {"text": text, "pick": pick})
        return {k: src.asked[-1][3][k] for k in ("to", "model", "reviewer", "split", "insist")}
    said = "用 opus 修好导出按钮，Codex 审"
    assert want(said) == {"to": "claude", "model": "opus", "reviewer": "codex", "split": None, "insist": False}
    assert want(said, to="codex", reviewer="claude")["model"] is None      # a model of the AI it was taken from
    assert want(said, to=None, reviewer=None) == {"to": None, "model": None, "reviewer": None, "split": None, "insist": False}
    assert want(said, split=True)["insist"] is True


def test_a_secret_is_refused_and_goes_nowhere():
    src = Source()
    page = chatdesk.Page(src)
    assert _bad(page.post, API + "/plan", {"text": f"用 {KEY} 登录"}) == "secret"
    for what in ("more", "answer"):
        assert _bad(page.post, API + "/act", {"what": what, "id": "n1", "value": KEY}) == "secret"
    assert not src.asked


@pytest.mark.parametrize("path, body", [
    ("/plan", {"text": 5}), ("/plan", {"text": "  "}), ("/plan", {"text": "x" * (chatdesk.TEXT_MAX + 1)}),
    ("/plan", {"text": "x", "project": 1}), ("/plan", {"text": "x", "pick": []}), ("/plan", {"text": "x", "pick": {"check": "rm"}}),
    ("/plan", {"text": "x", "pick": {"to": "--yes"}}), ("/plan", {"text": "x", "pick": {"split": "yes"}}),
    ("/start", {}), ("/start", {"nonce": ["a"]}), ("/act", {"what": "delete", "id": "a"}), ("/act", {"what": ["stop"]}),
    ("/act", {"what": "stop", "id": "../x"}), ("/act", {"what": "answer", "id": "a", "value": True}), ("/act", {"what": "more", "id": "a"}),
    ("/elsewhere", {}),
])
def test_an_odd_request_is_refused_before_the_source_sees_it(path, body):
    src = Source()
    with pytest.raises(chatdesk.Bad):
        chatdesk.Page(src).post(API + path, body)
    assert not src.asked


# -- the made-up source

def test_a_made_up_job_goes_through_its_life():
    clock = [1000.0]
    src = chatdesk_sample.Sample(now=lambda: clock[0])
    page = chatdesk.Page(src, now=lambda: clock[0])
    plan = page.post(API + "/plan", {"text": "修好导出按钮，Codex 写，Claude 审", "project": "shop-api"})
    assert (plan["to"], plan["reviewer"], plan["split"], plan["undo"]) == ("codex", "claude", False, True)
    job = page.post(API + "/start", {"nonce": plan["nonce"]})["id"]

    def group():
        return next(r["group"] for r in page.get(API)["jobs"] if r["id"] == job)
    seen = []
    for _ in range(30):
        seen += [group()] if group() not in seen else []
        clock[0] += 1
    assert seen == ["doing", "reviewing", "done"]

    def act(what, value=None):
        return page.post(API + "/act", {"what": what, "id": job, "value": value})["ok"]
    assert act("undo") and page.get(f"{API}/job/{job}")["closed"] == "undone"
    assert act("undo_back") and page.get(f"{API}/job/{job}")["closed"] is None
    assert act("more", "再加一个测试") and group() == "doing"
    assert act("stop") and page.get(f"{API}/job/{job}")["state"] == "stopped" and not act("stop")
    assert act("go_on") and group() == "doing"
    page.post(API + "/act", {"what": "stop_all"})
    assert not [r for r in page.get(API)["jobs"] if r["state"] == "running"]


def test_a_split_that_is_not_worth_it_is_said_and_done_only_when_insisted_on():
    page = chatdesk.Page(chatdesk_sample.Sample())
    ask = {"text": "分工做：改个错别字", "project": "shop-api"}
    first = page.post(API + "/plan", ask)
    assert first["split"] is False and "not_worth_split" in first["notes"]
    again = page.post(API + "/plan", {**ask, "pick": {"split": True}})
    assert again["split"] is True and all(p["by"] and p["not"] and p["done"] for p in again["pieces"])


# -- the server

@pytest.fixture
def served(tmp_path):
    srv = ui.UI(Paths(tmp_path / "their-hub"), None, chat=chatdesk.Page(chatdesk_sample.Sample()))
    threading.Thread(target=srv.serve, daemon=True).start()
    yield srv
    srv.stop()
    assert not (tmp_path / "their-hub").exists()                                 # made-up data leaves the person's records alone


def test_the_page_answers_behind_the_same_checks_as_the_others(served):
    assert get(served, API)[0] == 200
    assert get(served, API, token="wrong")[0] == 403
    assert get(served, API + "/job/nope")[0] == 404 and get(served, "/api/data")[0] == 404
    code, plan = post(served, API + "/plan", {"text": "修好导出按钮", "project": "shop-api"})
    assert code == 200
    for origin in ("https://example.com", "null"):
        assert post(served, API + "/start", {"nonce": plan["nonce"]}, origin=origin)[0] == 403
    assert post(served, API + "/start", None, raw=b"[1]")[0] == 400
    assert post(served, "/api/act/prepare", {})[0] == 404                  # the other pages' buttons are not here
    assert post(served, API + "/start", {"nonce": plan["nonce"]}) == (200, {"id": "n1"})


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
    for made in ("e_", "ask_", "rev_", "rev_none_", "no_rev_", "why_", "proof_", "pw_", "g_", "n_"):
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
