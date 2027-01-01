"""`ccx ui --chat` (docs/chat-page.md): what the page may ask for, its made-up data, its words, and one click through in a real
browser. No AI, no hub, no cost. How a sentence is heard: tests/test_chat_hear.py."""
import http.client
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ccx import apispec, chatdesk, chatdesk_sample, cli, ui
from ccx.config import Paths
from _api_answers import answer_faults
from test_ui_conv import get, post
from test_ui_runs import HeadlessBrowser

STATIC = Path(ui.__file__).resolve().parent / "ui_static"
WORDS = json.loads((STATIC / "chat-strings.json").read_text(encoding="utf-8"))
API = "/api/v1/"
SPEC = apispec.load()
KEY = "sk-ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789ABCD"


# -- what gets through to the interface behind the page

class Source:
    def __init__(self):
        self.asked = []

    def call(self, name, asked):
        self.asked.append((name, asked))
        return {"version": 1, "ok": True, "data": {}}

    kind = not_you = None


def test_a_call_goes_through_as_it_is():
    src = Source()
    for name, ask in (("go_on", {"job": "a", "seen": "r1", "say": "Codex 写，再短一点"}), ("plan", {"wish": {"task": "fix it", "to": {"agent": "codex"}}, "open": "p-1", "lang": "zh"})):
        assert chatdesk.Page(src).call(name, ask)["ok"] and src.asked.pop() == (name, ask)


def test_ccx_is_told_what_was_meant_and_never_hears_the_sentence():
    src = Source()
    page = chatdesk.Page(src)
    assert page.call("plan", {"text": "修登录，Codex 写，Claude 审", "open": "p-1", "lang": "zh"})["ok"]
    whole = {"task": "修登录", "to": {"agent": "codex"}, "reviewer": {"agent": "claude"}}
    assert src.asked.pop() == ("plan", {"open": "p-1", "lang": "zh", "wish": whole})
    # its own questions get their answers; those about the sentence stay here
    assert page.call("plan", {"text": "修登录，Codex 写，Claude 审", "wish": whole, "picked": "p-2"})["ok"]
    assert src.asked.pop() == ("plan", {"wish": whole, "picked": "p-2"})
    demo = Demo()
    calls, real = [], demo.call
    demo.call = lambda name, asked: calls.append((name, asked)) or real(name, asked)
    got = demo("plan", text="Codex 或者 Claude 都行，修导出按钮", project="p-shop", lang="zh")
    assert got["ask"]["ask"] == "你提到了 Codex、Claude，要谁做什么？" and got["project"] == "p-shop" and [c[0] for c in calls] == ["look"]
    assert demo("plan", text="Codex 或者 Claude 都行，修导出按钮", project="p-shop", wish=got["wish"], picked="0/do:codex")["plan"]["by"]["agent"] == "codex"
    assert calls[-1] == ("plan", {"project": "p-shop", "wish": {"task": "Codex 或者 Claude 都行，修导出按钮", "to": {"agent": "codex"}}})


@pytest.mark.parametrize("ask", [{"text": " "}, {"text": "x", "wish": {"to": "codex"}}, {"text": "x", "wish": {"reviewer": {}}}, {"text": "x", "wish": {"to": {"agent": "codex", "model": 5}}},
                                 {"text": "x", "wish": {"not_these": "codex"}}, {"text": "x", "wish": {"not_these": [["codex"]]}}, {"text": "x", "wish": ["to"]}, {"text": "x", "picked": "0/delete"}])
def test_a_wish_that_cannot_be_read_is_said_so(ask):
    src = Source()
    assert chatdesk.Page(src).call("plan", ask)["error"]["code"] == "bad_request" and not src.asked


def test_one_that_is_not_on_this_computer_can_be_named_all_the_same():
    class Two(Source):
        def call(self, name, asked):
            return {"version": 1, "ok": True, "data": {"agents": [{"agent": "claude"}, {"agent": "codex"}]}}
    ask = chatdesk.Page(Two()).call("plan", {"text": "Codex 和 Gemini 都别碰，改首页标题"})["data"]["ask"]
    assert {"key": "0/not:codex,antigravity", "say": "Leave Codex and Antigravity out"} in ask["options"]


def test_only_those_that_are_installed_are_offered_and_each_can_be_taken():
    class Three(Source):
        def call(self, name, asked):
            super().call(name, asked)
            return {"version": 1, "ok": True, "data": {"agents": [{"agent": "claude", "installed": True}, {"agent": "dsh", "installed": True}, {"agent": "codex", "installed": False}]} if name == "look" else {}}
    src, ask = Three(), {"text": "让 Kimi 写，修登录"}
    got = chatdesk.Page(src).call("plan", ask)["data"]
    assert [o["key"] for o in got["ask"]["options"]] == ["0/do:claude", "0/do:dsh", "0/any"]
    assert chatdesk.Page(src).call("plan", {**ask, "wish": got["wish"], "picked": "0/do:dsh"})["ok"]
    assert src.asked[-1] == ("plan", {"wish": {"task": "修登录", "to": {"agent": "dsh"}}})


def test_ccx_not_answering_is_passed_on():
    class Down(Source):
        def call(self, name, asked):
            return {"version": 1, "ok": False, "error": {"code": "not_found", "say": "gone"}}
    assert chatdesk.Page(Down()).call("plan", {"text": "Codex 或者 Claude 都行，修导出按钮"})["error"]["code"] == "not_found"


@pytest.mark.parametrize("ask", [{"text": 5}, {"text": "x" * (chatdesk.TEXT_MAX + 1)}, {"text": "x", "wish": {"task": 5}}, {"text": "x", "wish": [[[["a"]]]]}, {"text": "x", "not_secret": "yes"},
                                 {"text": "x", "wish": {"to": {"task": "a"}}}, {"text": "x", "nothing": 1}])
def test_an_odd_call_never_reaches_it(ask):
    src = Source()
    assert chatdesk.Page(src).call("plan", ask)["error"]["code"] == "bad_request" and not src.asked


# -- the made-up data

class Demo:
    """The page's side of the calls, on a clock of its own. Each question and each answer has to fit the interface."""
    kind = not_you = None

    def __init__(self):
        self.now, self.n = 1000.0, 0
        self.sample = chatdesk_sample.Sample(now=lambda: self.now)
        self.page = chatdesk.Page(self)

    def call(self, name, asked):
        out = self.sample.call(name, asked)
        assert answer_faults(SPEC, name, out) == []
        return out

    def __call__(self, name, **asked):
        if name in ("start", "go_on", "stop", "accept", "undo", "answer") and "request_id" not in asked:
            self.n += 1
            asked["request_id"] = f"w-{self.n}"
        out = self.page.call(name, asked)
        return out["data"] if out["ok"] else out["error"]["code"]

    def row(self, job):
        return self("job", id=job)["job"]


def test_the_test_command_of_the_made_up_projects():
    demo = Demo()
    plan = demo("plan", text="修好导出按钮，Codex 写", open="p-docs")["plan"]
    assert (plan["tests"]["state"], plan["tests"]["cmd"], "check" in plan) == ("found", "npm test", False)
    assert demo("answer", need="tests-p-docs", option="nothing") == "bad_request"
    demo("answer", need="tests-p-docs", option=plan["tests"]["ask"]["options"][0]["key"])
    plan = demo("plan", text="修好导出按钮，Codex 写", open="p-docs")["plan"]
    assert (plan["tests"]["state"], plan["check"]) == ("agreed", "project-tests")
    job = demo("start", plan=plan["id"])["done"]["job"]["id"]
    demo.now += 60
    assert demo("job", id=job)["check_ran"] == "npm test"
    demo("answer", need="tests-p-docs", say="npm run all")
    assert demo("plan", text="修好导出按钮", open="p-docs")["plan"]["tests"]["cmd"] == "npm run all"
    demo("answer", need="tests-p-docs", option="off")
    assert demo("plan", text="修好导出按钮", open="p-docs")["plan"]["tests"]["state"] == "found"
    assert demo("plan", text="修好导出按钮", open="p-photos")["plan"]["tests"]["state"] == "none"


def test_a_plan_starts_nothing_and_a_start_takes_it_once():
    demo = Demo()
    plan = demo("plan", text="修好导出按钮，Codex 写，Claude 审", open="p-shop")["plan"]
    assert (plan["by"]["agent"], plan["reviewer"]["agent"], plan["can_undo"]) == ("codex", "claude", "yes")
    before = len(demo("look")["jobs"])
    assert demo("start", plan="made-up") == "changed"
    job = demo("start", plan=plan["id"], request_id="one")["done"]["job"]["id"]
    assert demo("start", plan=plan["id"], request_id="one")["done"]["job"]["id"] == job          # sent again: the same job
    assert demo("start", plan=plan["id"]) == "changed" and len(demo("look")["jobs"]) == before + 1
    assert demo("start", plan="another", request_id="one") == "bad_request"                    # one id, two wishes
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
    assert seen == ["doing", "reviewing", "ended"] and (row["state"], row["proof"], row["review"]) == ("done", "reviewed", "passed") and demo("job", id=job)["reviewer_said"]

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
    assert demo("stop", job=job)["stopped"] == [job] and (demo.row(job)["state"], demo.row(job)["proof"]) == ("stopped", "unfinished")
    assert [f["job"] for f in demo("stop", job=job)["failed"]] == [job]               # it had ended already: said, not passed over
    act("go_on")
    assert job in demo("stop", all=True)["stopped"] and not [r for r in demo("look")["jobs"] if r["state"] == "running"]
    assert demo("stop") == "bad_request"                                              # nothing named is not everything


def test_another_ai_goes_on_with_a_made_up_job():
    demo = Demo()
    row = next(r for r in demo("look")["jobs"] if "go_on" in r["can"] and r["by"]["agent"] != "claude")
    assert demo("go_on", job=row["id"], seen=row["rev"], to={"agent": "claude"}, say="补一个测试")["done"]        # as the page sends it: no model
    new = demo.row(row["id"])
    assert new["state"] == "running" and new["by"]["agent"] == "claude" and new["by"]["model"]
    assert (new["moved"]["from"]["agent"], new["moved"]["to"]["agent"]) == (row["by"]["agent"], "claude")
    demo.now += 60
    row = demo.row(row["id"])
    assert demo("go_on", job=row["id"], seen=row["rev"], to={"agent": "kimi"}) == "bad_request"                 # it has none of that name


def test_a_question_is_answered_with_what_came_back():
    demo = Demo()
    text = "Codex 或者 Claude 都行，修导出按钮"
    first = demo("plan", text=text)
    assert "plan" not in first
    second = demo("plan", text=text, wish=first["wish"], picked="0/do:codex")
    assert "plan" not in second and [o["key"] for o in second["ask"]["options"]] == ["p-shop", "p-docs", "p-photos"]        # which project, next
    third = demo("plan", text=text, wish=second["wish"], picked="p-docs")
    assert (third["project"], third["plan"]["by"]["agent"]) == ("p-docs", "codex")
    assert demo("plan", text=text, wish=first["wish"], picked="rm -rf") == "bad_request"
    assert demo("plan", text="让 Kimi 写", wish={}, picked="0/any", open="p-shop")["ask"]["options"] == []           # still nothing said to do


def test_the_doer_is_never_made_its_own_reviewer():
    demo = Demo()
    got = demo("plan", text="改登录，Codex 写，Claude 审", open="p-shop")
    got = demo("plan", text="x", open="p-shop", wish={**got["wish"], "to": {"agent": "claude"}})
    assert "plan" not in got and "same/review:codex" in [o["key"] for o in got["ask"]["options"]]


def test_every_offered_answer_leads_to_a_plan():
    for text in ("Codex 写，别用 Claude，Claude 审，改登录", "Codex 或者 Claude 都行，修导出按钮", "Claude 来写 Claude 审，修登录", "Opus 写，Sonnet 审，重构登录", "让 Kimi 写个脚本", "Codex 审，Claude 也审，修登录",
                 "不用 Claude 审了，直接改导航栏", "Fable 写，Codex 审，改登录", "让 Codex 把登录页改了，算了别用它了"):
        demo = Demo()
        first = demo("plan", text=text, open="p-shop")
        assert first["ask"]["options"], text
        for option in first["ask"]["options"]:
            got, picked, n = first, option["key"], 0
            while "plan" not in got:
                got = demo("plan", text=text, open="p-shop", wish=got["wish"], picked=picked)
                picked, n = got.get("ask", {}).get("options", [{}])[0].get("key"), n + 1
                assert n < 6, text
            plan = got["plan"]
            assert plan["by"]["agent"] != plan.get("reviewer", {}).get("agent") and not {plan["by"]["agent"], plan.get("reviewer", {}).get("agent")} & set(got["wish"].get("not_these", [])), (text, option)


def test_the_text_names_the_project_unless_one_was_picked():
    demo = Demo()
    assert demo("plan", text="修 docs-site 的首页", open="p-shop")["project"] == "p-docs"
    assert demo("plan", text="修 docs-site 的首页", project="p-shop")["project"] == "p-shop"


@pytest.mark.parametrize("wish, options", [
    ({"reviewer": {"agent": "claude"}, "not_these": ["codex", "antigravity"]}, ["same/no_review"]),
    ({"not_these": ["claude", "codex", "antigravity"]}, ["same/do:claude", "same/do:codex", "same/do:antigravity"]),
    ({"reviewer": {"agent": "claude"}, "not_these": ["claude", "codex", "antigravity"]}, ["same/do:codex", "same/do:antigravity"]),
])
def test_nobody_left_to_do_it_is_asked_and_no_ban_is_passed_over(wish, options):
    demo = Demo()
    got = demo("plan", text="改登录", open="p-shop", wish=wish)
    assert "plan" not in got and [o["key"] for o in got["ask"]["options"]] == options
    for key in options:
        plan = demo("plan", text="改登录", open="p-shop", wish=got["wish"], picked=key)["plan"]
        assert plan["by"]["agent"] != plan.get("reviewer", {}).get("agent")
        assert plan["by"]["agent"] not in wish["not_these"] or key.endswith(plan["by"]["agent"])


def test_a_split_is_not_promised():
    demo = Demo()
    got = demo("plan", text="分工做：重构支付模块", open="p-shop")
    assert got["wish"]["split"] is True and "not_split" in got["plan"]["notes"]


def test_two_jobs_in_one_sentence_are_offered_one_by_one():
    demo = Demo()
    text = "分工做：Codex 写导出，Claude 写说明"
    ask = demo("plan", text=text, open="p-shop", lang="zh")["ask"]
    first, second, whole = ask["options"]
    assert "还不会" in ask["ask"] and first["say"] == "先派：写导出（Codex）" and first["then"] == [second["text"]] and second["then"] == [first["text"]]
    for o, who in ((first, "codex"), (second, "claude")):
        got = demo("plan", text=o["text"], open="p-shop")
        assert got["plan"]["by"]["agent"] == who and "split" not in got["wish"]
    got = demo("plan", text=text, open="p-shop", picked=whole["key"], wish={"task": text, "split": True})
    assert "not_split" in got["plan"]["notes"] and got["wish"]["task"] == text


def test_only_one_of_them_means_that_nobody_else_takes_part():
    demo = Demo()
    installed = {a["agent"] for a in demo("look")["agents"] if a.get("installed", True)}
    got = demo("plan", text="只用 Claude，把标题改成绿色", open="p-shop")
    assert got["wish"]["to"] == {"agent": "claude"} and set(got["wish"]["not_these"]) == installed - {"claude"} and got["wish"]["task"] == "把标题改成绿色"
    assert got["plan"]["by"]["agent"] == "claude" and "reviewer" not in got["plan"]
    wish = {**got["wish"], "reviewer": {"agent": "codex"}, "not_these": [a for a in got["wish"]["not_these"] if a != "codex"]}           # then a reviewer is clicked
    again = demo("plan", text="只用 Claude，把标题改成绿色", open="p-shop", wish=wish)
    assert again["plan"]["reviewer"]["agent"] == "codex"
    got = demo("plan", text="只用 Claude，Codex 审，把标题改成绿色", open="p-shop")
    assert got["plan"]["reviewer"]["agent"] == "codex" and "codex" not in got["wish"].get("not_these", [])


def test_the_job_to_go_on_with_is_picked_from_the_last_ones():
    demo = Demo()
    ask = demo("plan", text="继续昨天那个活，按钮改成绿色", open="p-shop", lang="zh")["ask"]
    *jobs, new = ask["options"]
    can = {j["id"]: j for j in demo("look", lang="zh")["jobs"] if "go_on" in j["can"]}
    assert 0 < len(jobs) <= chatdesk.LAST and all(o["key"].partition("/job:")[2] in can and o["text"] == "按钮改成绿色" for o in jobs)
    ends = [can[o["key"].partition("/job:")[2]] for o in jobs]
    assert ends == sorted(ends, key=lambda j: j.get("ended_at") or j["started_at"], reverse=True) and all(j["title"] in o["say"] for j, o in zip(ends, jobs))
    assert "plan" in demo("plan", text="继续昨天那个活，按钮改成绿色", open="p-shop", picked=new["key"], wish={"task": "继续昨天那个活，按钮改成绿色"})


def test_a_job_whose_time_cannot_be_read_is_offered_without_it(monkeypatch):
    def refused(at=None):
        raise OSError(22, "Invalid argument")
    monkeypatch.setattr(chatdesk, "time", type("Clock", (), {"localtime": staticmethod(refused), "strftime": time.strftime}))
    seen = {"projects": [{"id": "p", "name": "shop"}], "jobs": [{"id": "j", "title": "the button", "project": "p", "can": ["go_on"], "ended_at": -2720.0}]}
    assert chatdesk.Page._go_on(seen) == [("j", {"zh": "the button · shop", "en": "the button · shop"})]


def test_a_named_model_is_never_swapped_for_another():
    demo = Demo()
    assert demo("plan", text="Codex 写，Opus 审，改登录", open="p-shop")["plan"]["reviewer"]["model"] == "opus"
    got = demo("plan", text="Fable 写，改登录", open="p-shop")
    assert "plan" not in got and "fable" in got["ask"]["ask"] and [o["key"] for o in got["ask"]["options"]]


def test_a_name_that_is_not_asked_about_is_told_of():
    demo = Demo()
    for text in ("修一下 Gemini 的日志", "Codex 写的那段代码有 bug，修一下", "fix what Claude wrote"):
        assert "names_in_task" in demo("plan", text=text, open="p-shop")["plan"]["notes"], text
    assert demo("plan", text="改登录，Codex 写，Claude 审，先说说打算", open="p-shop")["plan"]["notes"] == ["says_first"]


def test_its_plan_first_touches_no_file_until_the_person_agrees():
    demo = Demo()
    plan = demo("plan", text="改登录，Codex 写，Claude 审", open="p-shop", wish={"tell_first": True})["plan"]
    assert plan["mode"] == "read" and "says_first" in plan["notes"]
    job = demo("start", plan=plan["id"])["done"]["job"]["id"]
    demo.now += 30
    row = demo.row(job)
    assert (row["state"], row["proof"]) == ("said_done", "own_word") and demo("job", id=job)["files"] == [] and demo("job", id=job)["said"]
    row = demo("go_on", job=job, seen=row["rev"], mode="write")["done"]["job"]
    assert (row["mode"], row["reviewer"]["agent"], row["lane"]) == ("write", "claude", "doing")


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
    srv = ui.UI(Paths(tmp_path / "their-hub"), None, chat=True, api=lambda: chatdesk.Page(chatdesk_sample.Sample()))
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
    served.api.call = boom
    assert post(served, API + "look", {})[0] == 500
    assert "KeyError" in capsys.readouterr().err                           # said in the window, and the server goes on


def test_a_page_closed_while_it_waits_for_news_leaves_no_trace_in_the_terminal(served, capsys):
    upto = post(served, API + "look", {})[1]["data"]["upto"]
    ask = json.dumps({"since": upto, "wait": 1}).encode()
    with socket.create_connection(("127.0.0.1", served.port)) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii" if os.name != "nt" else "hh", 1, 0))    # closed at once
        s.sendall(f"POST /api/v1/changes HTTP/1.1\r\nHost: 127.0.0.1:{served.port}\r\nOrigin: http://127.0.0.1:{served.port}\r\nX-CCX-Token: {served.token}\r\nContent-Type: application/json\r\nContent-Length: {len(ask)}\r\n\r\n".encode() + ask)
        time.sleep(.3)
    time.sleep(1.2)
    assert "Traceback" not in capsys.readouterr().err


def test_a_deleted_page_is_not_found_and_not_a_crash(served, monkeypatch, tmp_path):
    (tmp_path / "panels").mkdir()
    monkeypatch.setattr(ui, "STATIC", tmp_path)
    assert get(served, "/panels")[0] == 404
    assert get(served, "/chat.js")[0] == 404 and post(served, API + "look", {})[0] == 200


def test_the_demo_page_is_known_as_made_up(monkeypatch):
    from ccx import cli, ui
    made = []

    class Page:
        url = "http://127.0.0.1:1/#k=x"

        def __init__(self, *_, **kw):
            made.append(bool(kw.get("made_up")))

        def serve(self):
            return "test"
    monkeypatch.setattr(ui, "UI", Page)
    for more in ([], ["--demo"]):
        assert cli.main(["ui", "--chat", "--no-open", *more]) == 0
    assert made == [False, True]


@pytest.mark.parametrize("argv, page", [
    ([], "chat"), (["--chat"], "chat"), (["--port", "0"], "chat"), (["--project", "."], "chat"), (["--window"], "chat"), (["--chat", "--demo"], "chat"), (["--chat", "--days", "3"], "chat"),
    (["--overview"], "overview"), (["--overview", "--project", "."], "overview"), (["--days", "14"], "overview"), (["--days", "7"], "overview"), (["--demo"], "overview"), (["--overview", "--demo"], "overview"), (["--workbench"], "workbench")])
def test_which_page_opens(argv, page, tmp_path, monkeypatch):
    """The chat page by itself; what only the overview has (--days, --demo, --export) still means the overview."""
    opened = []

    class Page:
        url = "http://127.0.0.1:1/#k=x"
        once = lambda self: self.url                                             # noqa: E731

        def __init__(self, p, project=None, days=7, **kw):
            opened.append(("chat" if kw["chat"] else "workbench" if kw["workbench"] else "overview", project, days))

        def serve(self):
            return "test"
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.setattr(ui, "UI", Page)
    monkeypatch.setattr("ccx.chatdesk_window.open_window", lambda url: True)
    monkeypatch.setattr("ccx.demo.build", lambda base: Paths(tmp_path / "hub"))
    monkeypatch.setattr("ccx.demo.env", lambda base: {})
    monkeypatch.chdir(tmp_path)
    assert cli.main(["ui", *argv, *([] if "--window" in argv else ["--no-open"])]) == 0
    assert opened == [(page, tmp_path if "--project" in argv else None, {"14": 14, "3": 3}.get(argv[-1] if argv else "", 7))]


def test_the_setting_for_desktop_agents_keeps_its_page(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.setattr("ccx.commands.ui._serve", lambda p, project, days, a: opened.append(a.chat) or 0)
    (tmp_path / "hub" / "ccx").mkdir(parents=True)
    (tmp_path / "hub" / "ccx" / "tiers.toml").write_text("[ui]\nagent_friendly = true\n", encoding="utf-8")
    for argv in ([], ["--chat"]):
        assert cli.main(["ui", *argv]) == 0
    assert opened == [False, True]


def test_pages_that_do_not_go_together_are_said_so(capsys):
    for argv, said in ((["--chat", "--demo", "--workbench"], "live page"), (["--chat", "--changes"], "live page"), (["--chat", "--overview"], "live page"), (["--overview", "--workbench"], "of its own"),
                       (["--overview", "--changes"], "of its own"), (["--project", "no-such-folder"], "--overview")):
        assert cli.main(["ui", *argv]) == 2
        assert said in capsys.readouterr().err


def follow(srv, key=None, method="GET", site="same-origin"):
    """What the Overview link gets: the code, and where it leads."""
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    c.request(method, "/overview?k=" + (srv.token if key is None else key), headers={"Sec-Fetch-Site": site} if site else {})
    r = c.getresponse()
    r.read()
    return r.status, r.headers.get("Location")


def test_the_overview_is_opened_from_the_chat_page_and_outlives_it(tmp_path):
    p = Paths(tmp_path / "hub")
    srv = ui.UI(p, None, chat=True, api=lambda: chatdesk.Page(chatdesk_sample.Sample()), overview=lambda: ui.UI(p, None, 14))
    at = threading.Thread(target=srv.serve, daemon=True)
    at.start()
    try:
        for key in ("", "another", "%ff"):
            assert follow(srv, key) == (403, None)                                               # not without the page's key
        assert follow(srv, site="cross-site") == follow(srv, site="same-site") == (403, None)    # nor from a page that is elsewhere
        assert follow(srv, method="HEAD") == (405, None) and srv.beside is None
        code, out = follow(srv)
        old = srv.beside
        assert code == 303 and out == old.url and old.port != srv.port and old.token != srv.token and old.days == 14
        assert get(old, "/api/data")[0] == 200 and get(srv, "/api/data")[0] == 404              # each serves its own, and keeps its own key
        assert follow(srv, site=None) == (303, out)                                              # the one that is open
        old.why_stopped = "page closed"
        old.httpd.shutdown()
        assert follow(srv)[1] not in (None, out)                                                 # it was closed: another
        srv.why_stopped = "page closed"
        srv.httpd.shutdown()
        at.join(1.5)
        assert at.is_alive() and get(srv.beside, "/api/data")[0] == 200                          # the chat page is closed, the overview is not
        srv.beside.stop()
        at.join(10)
        assert not at.is_alive()
    finally:
        srv.stop()


def test_a_page_that_an_ai_opened_leads_to_no_other(tmp_path):
    srv = ui.UI(Paths(tmp_path / "hub"), None, chat=True, inside="why", api=lambda: chatdesk.Page(chatdesk_sample.Sample()), overview=lambda: pytest.fail("opened"))
    threading.Thread(target=srv.serve, daemon=True).start()
    try:
        assert follow(srv) == (403, None)
    finally:
        srv.stop()


def test_an_overview_that_cannot_be_started_is_said(tmp_path):
    def full():
        raise OSError("no port")
    srv = ui.UI(Paths(tmp_path / "hub"), None, chat=True, api=lambda: chatdesk.Page(chatdesk_sample.Sample()), overview=full)
    threading.Thread(target=srv.serve, daemon=True).start()
    try:
        assert follow(srv) == (500, None) and srv.beside is None
    finally:
        srv.stop()


def test_the_overview_does_not_open_while_the_shared_folder_is_away(tmp_path, monkeypatch):
    srv = ui.UI(Paths(tmp_path / "hub"), None, chat=True, api=lambda: chatdesk.Page(chatdesk_sample.Sample()), overview=lambda: pytest.fail("opened"))
    threading.Thread(target=srv.serve, daemon=True).start()
    monkeypatch.setattr(ui, "hub_away", lambda p: "away")
    try:
        assert follow(srv) == (409, None)
    finally:
        srv.stop()


def test_made_up_data_has_no_overview_of_the_real_projects(served):
    assert follow(served) == (404, None)


# -- its words, and that it can be served from elsewhere later

def _inside(js: str, at: int) -> str:
    """The first argument of a call whose bracket opens just before `at`."""
    depth = 0
    for end in range(at, len(js)):
        depth += (js[end] in "([{") - (js[end] in ")]}")
        if depth < 0 or not depth and js[end] == ",":
            return js[at:end]
    return js[at:]


def test_both_languages_have_every_word_the_page_asks_for():
    js = (STATIC / "chat.js").read_text(encoding="utf-8")
    assert WORDS["zh"].keys() == WORDS["en"].keys()
    asked = set(re.findall(r'\bt\("(\w+)"[,)]', js))
    assert len(asked) > 40 and asked <= WORDS["en"].keys(), asked - WORDS["en"].keys()
    either = {w for m in re.finditer(r'\bt\((?!")', js) for w in re.findall(r'[?:] "(\w+)"', _inside(js, m.end())) if not w.endswith("_")}
    assert len(either) > 15 and "before_unknown_skip" in either and either <= WORDS["en"].keys(), either - WORDS["en"].keys()
    judged = {*re.findall(r'proof [!=]== "(\w+)"', js), *(w for a in re.findall(r"\[([^\[\]]*)\]\.includes\(\w+\.proof\)", js) for w in re.findall(r'"(\w+)"', a))}
    assert "own_word" in judged and judged <= SPEC["words"]["proof"]["words"].keys(), judged
    for made in ("e_", "rev_", "rev_none_", "no_rev_", "why_", "proof_", "state_", "taken_", "c_", "g_", "n_"):
        assert any(k.startswith(made) for k in WORDS["en"]), made
    for made, kind, not_there in (("n_", "note", {"no_undo", "cost_unknown"}),              # beside the button and the price
                                  ("cost_", "why_cost", {"expected"}),                       # the plain "About $…"
                                  ("rev_", "why_review", {"small", "told_not_to", "read", "none_free", "no_git"}),        # nobody reviews
                                  ("rev_none_", "why_review", {"named", "big", "if_big", "always", "no_check"}),            # somebody does
                                  ("no_rev_", "why_review", set()), ("why_", "why", set()), ("taken_", "taken", set()),
                                  ("proof_", "proof", set()), ("step_", "step", set()), ("check_", "check", set()), ("pace_", "pace", set()), ("by_", "who", set()),
                                  ("raw_", "text_of", set()), ("c_", "confirm_state", {"yours"}),
                                  ("state_", "state", {"running", "done", "stopped"}),      # shown by its place
                                  ("review_", "review", {"not_yet", "skipped", "not_run", "missing", "unknown"})):
        assert {made + w for w in SPEC["words"][kind]["words"].keys() - not_there} <= WORDS["en"].keys()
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
        # what was picked stays: with Next pressed again, and with a click beside an open question
        settled = "document.getElementById('send').getAttribute('aria-disabled')==='false'"
        say = "(()=>{const s=document.getElementById('say');s.value=%s;s.dispatchEvent(new Event('input'));document.getElementById('box').requestSubmit()})()"
        line = "document.querySelector('#reply .line')?.innerText||''"
        b.evaluate(say % "'Fix the footer'")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        b.evaluate("document.querySelector('[data-f=change_who]').click();document.querySelector('[data-f=to-codex]').click()")
        b.wait_for(f"({line}).startsWith('Codex') && {settled}")
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(settled)
        assert b.evaluate(line).startswith("Codex")
        b.evaluate(say % "'Kimi writes, Qwen reviews. Fix the footer'")
        b.wait_for(f"({line}).includes('Kimi') && {settled}")
        b.evaluate("document.querySelector('#reply [data-f=o1]').click()")
        b.wait_for(f"({line}).includes('Qwen') && {settled}")
        b.evaluate("(()=>{const p=document.getElementById('project');p.value='p-docs';p.dispatchEvent(new Event('change'))})()")
        b.wait_for(settled)
        assert "Qwen" in b.evaluate(line)
        b.evaluate("document.querySelector('#reply [data-f=o0]').click()")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        said = b.evaluate("document.querySelector('#reply').innerText")
        assert "Fix the footer" in said and "Codex" in said and "Claude sonnet reviews" in said and "docs-site" in said
        b.evaluate("document.querySelector('[data-f=start]').click()")
        b.wait_for(f"!!document.querySelector('[data-f=stopall]') && {settled}")
        b.evaluate(say % "'Fix the header'")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {settled}")
        # clicks made while an answer is on its way are not lost
        b.evaluate("(()=>{const f=window.fetch;window.slow=u=>new Promise(d=>setTimeout(d,u.endsWith('/plan')?150:0));window.fetch=async(u,o)=>{await window.slow(u);return f(u,o)};"
                   "for(const k of ['change_who','to-codex','rev-claude'])document.querySelector(`[data-f=${k}]`).click();const p=document.getElementById('project');p.value='p-photos';"
                   "p.dispatchEvent(new Event('change'))})()")
        b.wait_for("(document.querySelector('#reply').innerText).includes('photos')")
        said = b.evaluate("document.querySelector('#reply').innerText")
        assert "Codex" in said and "Claude sonnet reviews" in said
        # a stop that got no answer is not taken for the next one; any other click keeps its number
        b.evaluate("(()=>{const f=window.fetch;window.ids={stop:[],start:[]};window.fetch=(u,o)=>{const n=u.split('/').pop();if(!ids[n])return f(u,o);"
                   "ids[n].push(JSON.parse(o.body).request_id);return Promise.reject(new Error('cut'))}})()")
        for name in ("start", "stop"):
            for n in (1, 2):
                b.evaluate(f"document.querySelector('[data-f={'start' if name == 'start' else 'stopall'}]').click()")
                b.wait_for(f"ids.{name}.length==={n} && {settled}")
        assert b.evaluate("ids.start[0]===ids.start[1] && ids.stop[0]!==ids.stop[1]")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_lost_answer_and_a_job_under_review_in_a_browser(served, tmp_path):
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('[data-f=s4]')")
        b.evaluate("localStorage.setItem('ccx-chat-lang','en')")
        if b.evaluate("document.documentElement.lang") != "en":
            b.evaluate("document.getElementById('lang').click()")
        # as the server would answer: the first "go on" is lost, and the job has moved on by the time it is tried again
        b.evaluate("(()=>{const f=window.fetch;window.sent=[];window.change=d=>d;window.fetch=async(u,o)=>{const n=u.split('/').pop();"
                   "if(n==='go_on'){sent.push(JSON.parse(o.body));if(sent.length===1)throw new Error('cut')}"
                   "const r=await f(u,o);if(n!=='job')return r;const out=await r.json();if(out.ok)out.data=change(out.data);return new Response(JSON.stringify(out),{status:r.status})}})()")
        b.evaluate("document.querySelector('[data-f=s4]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        free = "document.getElementById('send').getAttribute('aria-disabled')==='false'"
        send = "document.querySelector('#job [data-f=sendform]').click()"
        b.evaluate("window.change=d=>({...d,job:{...d.job,rev:'moved on'}});document.querySelector('#job [data-f=more]').click()")
        b.evaluate("(()=>{const w=document.getElementById('words');w.value='x'.repeat(100001);w.dispatchEvent(new Event('input'))})();" + send)
        assert b.evaluate("sent.length") == 0 and "long" in b.evaluate("document.getElementById('toast').innerText")
        b.evaluate("(()=>{const w=document.getElementById('words');w.value='one more button';w.dispatchEvent(new Event('input'))})();" + send)
        b.wait_for(f"sent.length===1 && {free}")
        b.evaluate(send)
        b.wait_for(f"sent.length===2 && {free}")
        assert b.evaluate("JSON.stringify(sent[0])===JSON.stringify(sent[1]) && !document.getElementById('words')")
        # the review begins after the check; what a finished job says stays there beside a question about it
        shown = "document.getElementById('job').innerText"
        look = "document.querySelector('[data-f=close]').click();window.change=d=>({...d,findings:[],reviewer_said:undefined,job:{...d.job,%s}});document.querySelector('[data-f=s4]').click()"
        rev = "lane:'reviewing',state:'running',reviewer:{agent:'claude'},review:'not_yet',proof:'not_yet',check:'%s'"
        for check, now in (("not_yet", 0), ("passed", 1)):
            b.evaluate(look % (rev % check))
            b.wait_for(f"[...document.querySelectorAll('#job .way li')].findIndex(n=>n.classList.contains('now'))==={now}")
        b.evaluate(look % "lane:'done',state:'said_done',reviewer:{agent:'claude'},review:'passed',proof:'reviewed'")
        b.wait_for(f"({shown}).includes('Reviewed, no problem found.')")
        # the named one did not finish it; steps without a price; a problem found later stands beside the result
        b.evaluate(look % "lane:'done',state:'said_done',need:undefined,moved:{from:{agent:'codex'},to:{agent:'claude'},why:'quota',named:true},spent:{usd:null,unpriced:2}")
        b.wait_for(f"({shown}).includes('You named Codex') && ({shown}).includes('What 2 more steps cost is not fully known')")
        # clicks beside an open question go along with its answer, also what was taken back, and a new language does not lose them
        text = "document.querySelector('#reply').innerText"
        say = "(()=>{const s=document.getElementById('say');s.value=%s;s.dispatchEvent(new Event('input'));document.getElementById('box').requestSubmit()})()"
        click = "document.querySelector('[data-f=%s]').click()"
        b.evaluate(click % "close" + ";" + say % "'Do not use Claude, have Kimi write it. Fix the footer.'")
        b.wait_for(f"({text}).includes('Kimi') && {free}")
        b.evaluate("document.querySelector('[data-f=rev-claude]')||document.getElementById('who').click()")
        b.evaluate(click % "rev-claude" + ";document.getElementById('lang').click()")
        b.wait_for(f"/[\u4e00-\u9fff]/.test({text}) && {free}")
        b.evaluate("document.getElementById('lang').click()")
        b.wait_for(f"({text}).includes('cannot be used') && {free}")
        while not b.evaluate("!!document.querySelector('[data-f=start]')"):
            b.evaluate("document.querySelector('#reply [data-f=o0]').click()")
            b.wait_for(free)
        assert "Claude sonnet reviews" in b.evaluate(text) and "without Claude" not in b.evaluate(text)
        # a click beside a question is over with the text it was about
        b.evaluate(say % "'Codex or Claude, fix the footer'")
        b.wait_for(f"({text}).includes('What for') && {free}")
        b.evaluate(click % "to-codex" + ";" + say % "'Claude writes. Fix the title'")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {free}")
        assert b.evaluate("document.querySelector('#reply .line').innerText").startswith("Claude")
        # picked after a text was refused for what looks like a key
        b.evaluate(say % json.dumps("Codex writes. Fix the header " + KEY))
        b.wait_for(f"!!document.querySelector('[data-f=notsecret]') && {free}")
        b.evaluate("document.querySelector('[data-f=to-antigravity]')||document.getElementById('who').click()")
        b.evaluate(click % "to-antigravity" + ";" + click % "notsecret")
        b.wait_for("!!document.querySelector('[data-f=start]')")
        assert b.evaluate("document.querySelector('#reply .line').innerText").startswith("Antigravity")
        # a click before the answer keeps who was left out; a name taken for a part of the task is told of
        b.evaluate("(()=>{const f=window.fetch;window.fetch=async(u,o)=>{if(u.endsWith('/plan'))await new Promise(d=>setTimeout(d,150));return f(u,o)}})();"
                   + say % "'Do not use Claude. Fix the header and the Antigravity log'" + ";" + click % "rev-codex")
        b.wait_for(f"({text}).includes('Codex gpt-6.3-astra reviews') && {free}")
        said = b.evaluate(text)
        assert "without Claude" in said and b.evaluate("document.querySelector('#reply .line').innerText").startswith("Antigravity")
        b.evaluate(say % "'Fix the header and the Antigravity log'")
        b.wait_for(f"({text}).includes('You mention an AI in the task') && {free}")
        # when nobody knows whether it started, what was clicked meanwhile makes no second plan
        b.evaluate("(()=>{const f=window.fetch;window.plans=0;window.fetch=async(u,o)=>{const n=u.split('/').pop();if(n==='plan')plans++;if(n==='start'){await new Promise(d=>setTimeout(d,100));throw new Error('cut')}return f(u,o)}})();"
                   + click % "start" + ";" + click % "to-codex")
        b.wait_for(free)
        assert b.evaluate("plans") == 0 and b.evaluate("document.querySelector('#reply .line').innerText").startswith("Claude sonnet does it")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_waits_for_the_person_without_a_job_is_shown_and_counted_once(served, tmp_path, monkeypatch):
    look, more = chatdesk_sample.Sample._look, [
        {"id": "n-own", "kind": "only_you", "ask": "Codex wants a higher cap", "options": [], "yourself": "If you agree, type in a terminal: `ccx config set run.max_usd 5` If not, leave it."},
        {"id": "n-new", "kind": "never_heard_of", "ask": "Something new", "options": [], "yourself": "ccx held"}]

    def with_more(self, asked):
        out = look(self, asked)
        # the job of the first one is among those further down that were not sent: counted in `counts`, and a need of its own
        gone = next(j for j in out["jobs"] if j.get("need"))
        return {**out, "jobs": [j for j in out["jobs"] if j is not gone], "needs": [*out["needs"], *more]}
    monkeypatch.setattr(chatdesk_sample.Sample, "_look", with_more)
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('.needs')")
        b.evaluate("document.documentElement.lang === 'en' || document.getElementById('lang').click()")
        b.wait_for("document.documentElement.lang === 'en' && !!document.querySelector('.needs')")
        text = b.evaluate("document.querySelector('.needs').innerText")
        shown = b.evaluate("document.querySelectorAll('.needs .jobs > li').length")
        assert str(shown) == b.evaluate("document.querySelector('.needs .count').innerText") and shown >= 3, text
        assert "If you agree, type in a terminal: ccx config set run.max_usd 5 If not, leave it." in text and "ccx held" in text
        assert b.evaluate("[...document.querySelectorAll('.needs code')].map(c=>c.innerText).join()") == "ccx config set run.max_usd 5"
        # words only where they would be taken: the one of the job that is not in the list
        assert b.evaluate("[...document.querySelectorAll('.needs [data-f^=own]')].map(n=>n.dataset.f).join()") == "ownn-41"
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_an_answer_to_a_question_without_a_job_is_never_lost_in_silence(served, tmp_path, monkeypatch):
    look = chatdesk_sample.Sample._look

    def without_its_job(self, asked):
        out = look(self, asked)
        return {**out, "jobs": [j for j in out["jobs"] if not j.get("need")]}
    monkeypatch.setattr(chatdesk_sample.Sample, "_look", without_its_job)
    b, own = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser")), "document.querySelector('.needs [data-f=ownn-41]')"
    words = "(v=>{const w=document.getElementById('words');w.value=v;w.dispatchEvent(new Event('input'))})(%s)"
    locked, send = "document.getElementById('words')?.readOnly", "document.querySelector('[data-f=sendform]').click()"
    try:
        b.call("Emulation.setDeviceMetricsOverride", {"width": 1300, "height": 800, "deviceScaleFactor": 1, "mobile": False})
        b.call("Page.navigate", {"url": served.url})
        b.wait_for(f"!!{own}")
        b.evaluate("document.documentElement.lang === 'en' || document.getElementById('lang').click()")
        b.evaluate(f"{own}.click();{send}")
        assert "Write your answer first" in b.evaluate("document.getElementById('toast').innerText")
        # refused: the words stay and can be changed
        b.evaluate("window.real=window.fetch;window.hold=null;window.fetch=async(u,o)=>{if(u.endsWith('/answer')){await new Promise(d=>window.go=d);if(hold)throw new Error('cut')}return real(u,o)};hold=1")
        b.evaluate(words % "'the shop'" + ";" + send)
        b.wait_for("!!window.go && " + locked)
        # on its way: no file is taken that nothing would keep, and closing, another language or a second click make no new box to type in
        b.evaluate("(()=>{const d=new DataTransfer();d.items.add(new File(['x'],'late.txt'));document.getElementById('words').dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}))})()")
        assert b.evaluate("document.getElementById('formFiles').innerText") == ""
        for again in ("document.getElementById('lang').click()", f"document.querySelector('[data-f=closeform]').click();{own}.click()", f"{own}.click()", send):
            b.evaluate(again)
            assert b.evaluate(locked), again
        b.evaluate("go()")
        b.wait_for(f"!({locked})")
        assert b.evaluate("document.getElementById('words').value") == "the shop"
        # sent, and closed and opened while it is on its way: it closes when it is done
        b.evaluate("hold=null;window.go=null;" + send)
        b.wait_for("!!window.go")
        b.evaluate(f"document.querySelector('[data-f=closeform]').click();{own}.click();go()")
        b.wait_for(f"!document.getElementById('words') && document.getElementById('job').hidden && !{own}")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_question_answered_elsewhere_while_an_answer_is_written_says_so(served, tmp_path):
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('[data-f=s1]')")
        b.evaluate("document.documentElement.lang === 'en' || document.getElementById('lang').click()")
        b.evaluate("document.querySelector('[data-f=s1]').click()")
        b.wait_for("!!document.querySelector('#job [data-f^=own]')")
        b.evaluate("(()=>{document.querySelector('#job [data-f^=own]').click();const w=document.getElementById('words');w.value='the shop';w.dispatchEvent(new Event('input'))})()")
        assert post(served, API + "answer", {"need": "n-41", "say": "UTC", "request_id": "x"})[1]["ok"]
        b.wait_for("document.getElementById('jobForm').innerText.includes('was not sent')")
        assert b.evaluate("document.getElementById('words').value") == "the shop" and not b.evaluate("!!document.querySelector('[data-f=sendform]')")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_an_answer_that_arrived_without_a_word_back_is_not_called_unsent(served, tmp_path):
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('[data-f=s1]')")
        b.evaluate("document.documentElement.lang === 'en' || document.getElementById('lang').click()")
        b.evaluate("(()=>{const real=window.fetch;window.fetch=async(u,o)=>{const r=await real(u,o);if(u.endsWith('/answer'))throw new Error('cut');return r};document.querySelector('[data-f=s1]').click()})()")
        b.wait_for("!!document.querySelector('#job [data-f^=own]')")
        b.evaluate("(()=>{document.querySelector('#job [data-f^=own]').click();const w=document.getElementById('words');w.value='the shop';w.dispatchEvent(new Event('input'));document.querySelector('[data-f=sendform]').click()})()")
        b.wait_for("document.getElementById('jobForm').innerText.includes('no longer waits')")
        said = b.evaluate("document.getElementById('jobForm').innerText")
        assert "probably did" in said and "not sent" not in said and b.evaluate("document.getElementById('words').value") == "the shop"
    finally:
        b.close()


ASK = "(()=>{const s=document.getElementById('say');s.value=%s;s.dispatchEvent(new Event('input'));document.getElementById('box').requestSubmit()})()"
FREE = "document.getElementById('send').getAttribute('aria-disabled')==='false'"


def _open(served, tmp_path, lang="en"):
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    b.call("Page.navigate", {"url": served.url})
    b.wait_for("!!document.querySelector('.item')")
    b.evaluate(f"document.documentElement.lang.startsWith('{lang}') || document.getElementById('lang').click()")
    b.wait_for(f"document.documentElement.lang.startsWith('{lang}') && !!document.querySelector('.item')")
    return b


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("empty", [False, True])
def test_a_job_that_is_only_getting_ready_is_not_called_unreadable(served, tmp_path, monkeypatch, empty):
    """#2167: a job sent to the background has no record for a moment. Nothing is damaged then."""
    look, new = chatdesk_sample.Sample._look, {}

    def with_starts(self, asked):
        out = look(self, asked)
        return {**out, **({"jobs": [], "needs": []} if new and empty else {}), **new}
    monkeypatch.setattr(chatdesk_sample.Sample, "_look", with_starts)
    b = _open(served, tmp_path)
    notes = "[...document.querySelectorAll('#jobs .note')].map(n=>n.innerText).join('|')"
    reload = "Page.reload"
    try:
        assert b.evaluate(notes) == ""
        new["starting"] = [{"id": "20261231-081500-aaaa", "project": "p-shop"}, {"id": "20261231-081500-bbbb", "project": "p-shop", "gone": True}]
        b.call(reload)
        b.wait_for(f"{notes} !== ''")
        said = b.evaluate(notes)
        assert "getting ready: 1." in said and "could not be read" not in said
        assert "20261231-081500-bbbb" in said and "20261231-081500-aaaa" not in said         # the one to look at before it is sent again
        assert (b.evaluate("document.querySelectorAll('.item').length") == 0) is empty
        assert "Nothing" not in b.evaluate("document.querySelector('#jobs').innerText") or not empty
        new["unread"] = ["jobs"]
        b.call(reload)
        b.wait_for(f"{notes}.includes('could not be read')")
        assert "getting ready: 1." in b.evaluate(notes)
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_question_about_files_that_did_not_pass_shows_what_is_wrong_with_them(served, tmp_path):
    """The job waits for an answer, and its files wait too (ccx/apijobs.py `beside`): the button is one that takes files, and
    what the review found stands above it."""
    b = _open(served, tmp_path)
    try:
        b.evaluate("(()=>{const f=window.fetch;window.fetch=async(u,o)=>{const r=await f(u,o);if(!u.endsWith('/job'))return r;const out=await r.json();"
                   "Object.assign(out.data,{findings:[{say:'off by one in the loop',must:true,fixed:'no'}]});"
                   "Object.assign(out.data.job,{mode:'write',proof:'failed',review:'issues',in_folder:'no',can:['answer','accept','go_on']},window.more||{});"
                   "if(window.more?.resolved)out.data.findings[0].fixed='yes';"
                   "if(window.more?.reached)out.data.reached=window.more.reached;if(window.more?.why_review)Object.assign(out.data,{why_review:window.more.why_review,reviewer_said:''});"
                   "return new Response(JSON.stringify(out),{status:r.status})}})()")
        b.evaluate("document.querySelector('[data-f=s1]').click()")
        b.wait_for("document.querySelector('#job')?.innerText.includes('off by one in the loop')")
        said = b.evaluate("document.querySelector('#job').innerText")
        assert "Got it" not in said and "Did not pass" in said and "If you accept it as it is, this question is dropped." in said
        assert b.evaluate("document.querySelector('#job [data-f=accept]').innerText") == "Accept anyway"
        assert not b.evaluate("!!document.querySelector('#job .primary[data-f=accept]')")
        # it was stopped: nothing waits for the person, and the button is there
        b.evaluate("document.querySelector('[data-f=close]').click();window.more={state:'stopped',need:undefined,can:['accept','go_on']};"
                   "document.querySelector('[data-f=s1]').click()")
        b.wait_for("document.querySelector('#job')?.innerText.includes('Stopped.')")
        assert "off by one in the loop" in b.evaluate("document.querySelector('#job').innerText")
        # what the button says and what stands above it, by what is known of the files
        shown = lambda more: (b.evaluate("document.querySelector('[data-f=close]').click();window.more=" + json.dumps(more) + ";document.querySelector('[data-f=s1]').click()"),
                              b.wait_for(f"!!document.querySelector('#job [data-f=accept]') && (document.querySelector('#job [data-f=tests]')?.innerText ?? '').includes({more['x']!r})"),
                              b.evaluate("document.querySelector('#job').innerText"), b.evaluate("document.querySelector('#job [data-f=accept]').innerText"))[2:]
        said, button = shown({"proof": "unfinished", "review": "missing", "check": "missing", "x": "No tests were run."})
        assert button == "Accept without a review" and "Not finished" in said
        said, button = shown({"proof": "unfinished", "review": "skipped", "check": "passed", "x": "Tests passed."})
        assert button == "Accept anyway" and "Not finished" in said
        said, button = shown({"proof": "failed", "review": "issues", "check": "passed", "taken": "yes", "x": "Tests passed."})      # accepted, and not in the project yet
        assert button == "Accept anyway" and "Did not pass" in said and "off by one in the loop" in said and "Accepted." not in said
        said, button = shown({"mode": "read", "proof": "own_word", "review": "skipped", "in_folder": "yes", "x": ""})
        assert button == "Got it"
        said, button = shown({"proof": "reviewed", "review": "passed", "check": "missing", "state": "done", "x": "No tests were run."})
        assert button == "Accept anyway"
        assert "Reviewed" in said and "Checked" not in said and "cover" not in said
        # its check passes without the change too (#2380): not called reviewed, and the button says when nobody looked at it either
        for review, label in (("passed", "Accept anyway"), ("missing", "Accept without a review")):
            said, button = shown({"proof": "not_tested", "review": review, "check": "weak", "reached": "no", "state": "said_done", "x": "proves little"})
            assert button == label and "Not verified" in said and "Reviewed\n" not in said
        # several pieces merged as one run: the run has no check of its own, one of its pieces does. Not two lines that disagree
        said, button = shown({"proof": "not_tested", "review": "passed", "check": "missing", "reached": "no", "state": "said_done", "x": WORDS["en"]["reached_no"]})
        assert button == "Accept anyway" and "No tests were run." not in said
        said, button = shown({"proof": "not_tested", "review": "skipped", "check": "missing", "reached": "no", "why_review": "small", "state": "said_done", "x": WORDS["en"]["reached_no"]})
        assert WORDS["en"]["no_rev_small"] in said and WORDS["en"]["not_tested"] not in said
        primary = "[...document.querySelectorAll('#jobTop .acts .primary')].map(n=>n.dataset.f)"
        for proof, review, check, resolved, ready in (
            ("failed", "issues", "weak", False, False),
            ("unknown", "unknown", "passed", True, False),
            ("reviewed", "passed", "passed", False, False),
            ("reviewed", "passed", "passed", True, True),
        ):
            work = {"state": "done", "need": None, "can": ["accept", "go_on"], "proof": proof,
                    "review": review, "check": check, "resolved": resolved, "x": WORDS["en"]["check_" + check]}
            said, button = shown(work)
            assert "off by one" in said
            assert button == ("Accept" if ready else "Accept anyway")
            assert b.evaluate(primary) == (["accept"] if ready else ["more"])
            assert ("may put changes into the project" in said) is not ready
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_request_to_change_files_is_allowed_or_turned_down_with_a_click(served, tmp_path):
    """#2336: of a job that wrote before too. Where a yes has to be typed, the card says what, and it can still be turned down."""
    b = _open(served, tmp_path)
    try:
        b.evaluate("(()=>{const f=window.fetch;window.sent=[];window.opts=['write','no'];window.mode='write';"
                   "window.fetch=async(u,o)=>{if(u.endsWith('/answer')){sent.push(JSON.parse(o.body));throw new Error('cut')}const r=await f(u,o);"
                   "if(!u.endsWith('/job')&&!u.endsWith('/look'))return r;const out=await r.json(),d=out.data;"
                   "(d.needs||[]).filter(n=>n.job==='s1').forEach(n=>{delete n.in_words;Object.assign(n,{kind:'only_you',ask:'May it edit?',yourself:'Type `ccx run --after s1`',"
                   "options:opts.map(k=>({key:k,say:k==='no'?'Not needed':'Let it'}))})});"
                   "if(d.job)Object.assign(d.job,{mode,can:['answer','accept','go_on']});"
                   "return new Response(JSON.stringify(out),{status:r.status})}})()")
        buttons = "[...document.querySelectorAll('#job .opts button')].map(x=>x.innerText).join()"
        opened = lambda opts, mode: (b.evaluate(f"document.querySelector('#job [data-f=close]')?.click();window.opts={json.dumps(opts)};window.mode={mode!r};document.getElementById('lang').click()"),
                                     b.wait_for("document.documentElement.lang.startsWith('zh')"), b.evaluate("document.getElementById('lang').click()"),
                                     b.wait_for(f"document.documentElement.lang === 'en' && document.querySelector('[data-f=s1]').innerText.includes('May it edit?')"),
                                     b.evaluate("document.querySelector('[data-f=s1]').click()"), b.wait_for(f"({buttons}).includes('Not needed')"),
                                     b.evaluate("document.querySelector('#job').innerText"))[-1]
        for mode in ("write", "read"):
            said = opened(["write", "no"], mode)
            assert b.evaluate(buttons) == "Let it,Not needed" and "ccx run --after" not in said
            assert not b.evaluate("!!document.querySelector('#job [data-f=change]')")          # the same yes, once
        said = opened(["no"], "read")
        assert b.evaluate(buttons) == "Not needed" and "Type ccx run --after s1" in said
        b.evaluate("document.querySelector('#job .opts button').click()")
        b.wait_for("sent.length > 0")
        assert b.evaluate("sent[0].option + ',' + sent[0].need + ',' + ('say' in sent[0])") == "no,n-41,false"
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_tests_are_promised_only_where_there_are_some(served, tmp_path):
    """ccx runs a check only where one is set: elsewhere the plan, the job at work and its result say that nothing is tested."""
    b, plan = _open(served, tmp_path), "document.querySelector('#reply').innerText"
    try:
        assert b.evaluate("document.getElementById('project').value") == "p-shop"          # where the page was opened
        for project, tested, line, none in (("p-shop", True, "Claude does it, ccx runs the tests", "Only the tests ran."),
                                            ("p-docs", False, "Claude does it", "ccx had no tests to run either.")):
            b.evaluate(f"(()=>{{const p=document.getElementById('project');p.value='{project}';p.dispatchEvent(new Event('change'))}})()")
            b.evaluate(ASK % "'Claude writes, no review. Fix the footer'")
            b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
            said = b.evaluate(plan)
            assert ("When it is done, ccx runs: pytest -q" in said, WORDS["en"]["no_test_found"] in said) == (tested, not tested), said
            assert "No separate review, as you asked." in said and "still run" not in said
            b.evaluate("document.querySelector('[data-f=start]').click()")
            b.wait_for("!!document.querySelector('#job .way')")
            assert b.evaluate("document.querySelector('#job .way li').innerText").split("\n")[0] == line
            b.evaluate("document.querySelector('#job [data-f=stop]').click()")
            b.wait_for("!!document.querySelector('#job [data-f=goon]')")
            b.evaluate("document.querySelector('[data-f=close]').click()")
            # a small change nobody reviewed, as its result says it
            b.evaluate("(()=>{const f=window.plain=window.plain||window.fetch;window.fetch=async(u,o)=>{const r=await f(u,o);if(!u.endsWith('/job'))return r;const out=await r.json();"
                       "Object.assign(out.data,{why_review:'small'});Object.assign(out.data.job,{check:'%s',review:'skipped'});return new Response(JSON.stringify(out),{status:r.status})}})()"
                       % ("passed" if tested else "missing"))
            b.evaluate("document.querySelector('[data-f=s4]').click()")
            b.wait_for("document.querySelector('#job')?.innerText.includes('A small change: no separate review.')")
            assert none in b.evaluate("document.querySelector('#job').innerText")
            b.evaluate("document.querySelector('[data-f=close]').click();window.fetch=window.plain")
        # with nothing to test, a small change is reviewed too, and that is the reason
        b.evaluate(ASK % "'Claude writes. Fix the footer in docs-site'")
        b.wait_for(f"({plan}).includes('Codex gpt-6.3-astra reviews (ccx has no tests to run here') && {FREE}")
        assert "test the result" not in b.evaluate(plan)
    finally:
        b.close()


def test_the_same_words_again_are_not_taken_for_a_new_job_without_a_word():
    demo = Demo()
    ask = {"text": "Codex writes, no review. Fix the footer", "open": "p-shop"}
    first = demo("plan", **ask)["plan"]
    assert "same_as" not in first
    jid = demo("start", plan=first["id"])["done"]["job"]["id"]
    again = demo("plan", **ask)["plan"]
    assert (again["same_as"], again["notes"][0]) == (jid, "same_running")
    demo("stop", job=jid)
    assert "same_as" not in demo("plan", **ask)["plan"]                         # it came to nothing: to be done again


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_the_same_words_again_ask_first(served, tmp_path):
    b, plan = _open(served, tmp_path, "zh"), "document.querySelector('#reply').innerText"
    try:
        for n in (1, 2):
            b.evaluate(ASK % "'Codex 写，改一下页脚'")
            b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
            if n == 1:
                assert "再做一遍" not in b.evaluate(plan) and not b.evaluate("!!document.querySelector('[data-f=same]')")
                b.evaluate("document.querySelector('[data-f=start]').click()")
                b.wait_for("!!document.querySelector('#job .way')")
                b.evaluate("document.querySelector('[data-f=close]').click()")
        said = b.evaluate(plan)
        assert "同一句话的那件活正在做" in said and "再做一遍" in said and "开工" not in said
        assert b.evaluate("document.querySelector('#reply .primary').innerText") == "看那一件"
        b.evaluate("document.querySelector('[data-f=same]').click()")
        b.wait_for("document.querySelector('#job h2')?.innerText.includes('改一下页脚')")
    finally:
        b.close()


RELOAD = "(()=>{window.old=1;location.reload()})()"
FRESH = "window.old===undefined && !!document.querySelector('.item')"


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_was_not_sent_is_there_after_a_reload(served, tmp_path):
    b, say = _open(served, tmp_path), "document.getElementById('say').value"
    try:
        # half a sentence, with who was picked and for which project
        b.evaluate("(()=>{const s=document.getElementById('say');s.value='Fix the foo';s.dispatchEvent(new Event('input'));const p=document.getElementById('project');p.value='p-docs';"
                   "p.dispatchEvent(new Event('change'));document.getElementById('who').click();document.querySelector('[data-f=to-codex]').click()})()")
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && {say}!==''")
        assert b.evaluate(f"[{say},document.getElementById('project').value]") == ["Fix the foo", "p-docs"]
        assert "Codex" in b.evaluate("document.getElementById('who').innerText")
        # a plan that was shown is shown again, as it was picked
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && !!document.querySelector('[data-f=start]') && {FREE}")
        line = b.evaluate("document.querySelector('#reply .line').innerText")
        assert line.startswith("Codex") and "docs-site" in line
        # what was started is not
        b.evaluate("document.querySelector('[data-f=start]').click()")
        b.wait_for("!!document.querySelector('#job .way')")
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && {FREE}")
        assert b.evaluate(say) == "" and not b.evaluate("!!document.querySelector('#reply .card')")
        # what is being written about a job, open or closed
        write = "(()=>{const w=document.getElementById('words');w.value='%s';w.dispatchEvent(new Event('input'))})()"
        b.evaluate("document.querySelector('[data-f=s4]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        b.evaluate(write % "half a sen")
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && document.getElementById('words')?.value==='half a sen'")
        assert b.evaluate("document.activeElement.id") == "words"
        b.evaluate("document.querySelector('[data-f=closeform]').click()")
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && {FREE}")
        assert b.evaluate("document.getElementById('job').hidden")
        b.evaluate("document.querySelector('[data-f=s4]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        assert b.evaluate("document.getElementById('words').value") == "half a sen"
        # a key that was turned down is not kept anywhere, in the box or about a job
        b.evaluate(write % f"use {KEY}")
        b.evaluate("document.querySelector('[data-f=sendform]').click()")
        b.wait_for(f"!!document.querySelector('#jobForm [data-f=notsecret]') && {FREE}")
        b.evaluate("document.querySelector('[data-f=closeform]').click()")
        b.evaluate(ASK % f"'use {KEY}'")
        b.wait_for(f"!!document.querySelector('#reply [data-f=notsecret]') && {FREE}")
        b.evaluate("(()=>{addEventListener('pagehide',()=>localStorage.setItem('seen',JSON.stringify({...sessionStorage})))})()")
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && {FREE}")
        assert b.evaluate("localStorage.getItem('seen').includes('ccx-chat-left')") and KEY not in b.evaluate("localStorage.getItem('seen')") and b.evaluate(say) == ""
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_reload_while_ccx_does_not_answer_loses_nothing(served, tmp_path, monkeypatch):
    b = _open(served, tmp_path)
    try:
        b.evaluate("(()=>{const s=document.getElementById('say');s.value='Fix the foo';s.dispatchEvent(new Event('input'))})()")
        call = served.api.api.call
        monkeypatch.setattr(served.api.api, "call", lambda name, asked: {"version": 1, "ok": False, "error": {"code": "server", "say": "no"}})
        b.evaluate(RELOAD)
        b.wait_for("window.old===undefined && document.getElementById('say')?.value==='Fix the foo' && !document.getElementById('offline').hidden")
        monkeypatch.setattr(served.api.api, "call", call)
        b.wait_for(f"!!document.querySelector('.item') && document.getElementById('offline').hidden && {FREE}")
        assert b.evaluate("document.getElementById('say').value") == "Fix the foo"
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_second_reload_before_ccx_answered_loses_nothing(served, tmp_path, monkeypatch):
    b, say = _open(served, tmp_path), "document.getElementById('say')"
    off = "window.old===undefined && !document.getElementById('offline').hidden"
    try:
        b.evaluate("document.querySelector('[data-f=s4]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        b.evaluate("(()=>{const w=document.getElementById('words');w.value='half a sen';w.dispatchEvent(new Event('input'));const s=document.getElementById('say');s.value='Fix the foo';"
                   "s.dispatchEvent(new Event('input'));const p=document.getElementById('project');p.value='p-docs';p.dispatchEvent(new Event('change'));"
                   "document.getElementById('who').click();document.querySelector('[data-f=to-codex]').click()})()")
        call = served.api.api.call
        monkeypatch.setattr(served.api.api, "call", lambda name, asked: {"version": 1, "ok": False, "error": {"code": "server", "say": "no"}})
        for _ in range(3):
            b.evaluate(RELOAD)
            b.wait_for(off)
            assert b.evaluate(say + ".value") == "Fix the foo"               # it does not wait for ccx
        # looked away and back, and written on, while ccx is silent
        b.evaluate("(()=>{for(const h of [true,false]){Object.defineProperty(document,'hidden',{value:h,configurable:true});document.dispatchEvent(new Event('visibilitychange'))}"
                   f"const s={say};s.value+='ter';s.dispatchEvent(new Event('input'))}})()")
        b.evaluate(RELOAD)
        b.wait_for(off)
        monkeypatch.setattr(served.api.api, "call", call)
        b.wait_for(f"!!document.querySelector('.item') && document.getElementById('words')?.value==='half a sen' && {FREE}")
        assert b.evaluate(f"[{say}.value,document.getElementById('project').value]") == ["Fix the footer", "p-docs"]
        assert "Codex" in b.evaluate("document.getElementById('who').innerText")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_page_that_loads_unseen_keeps_what_was_written(served, tmp_path):
    b, say = _open(served, tmp_path), "document.getElementById('say').value"
    try:
        b.evaluate(ASK % "'Claude writes, no review. Fix the footer'")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
        b.call("Page.enable")
        unseen = b.call("Page.addScriptToEvaluateOnNewDocument", {"source": "Object.defineProperty(document,'hidden',{value:true,configurable:true})"})["identifier"]
        for _ in range(2):
            b.evaluate(RELOAD)
            b.wait_for(f"{FRESH} && document.hidden && {say}==='Claude writes, no review. Fix the footer'")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
        b.call("Page.removeScriptToEvaluateOnNewDocument", {"identifier": unseen})
        b.evaluate("(()=>{delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))})()")
        assert not b.evaluate("sessionStorage.getItem('ccx-chat-left')")                 # in sight it is on the page, and nowhere else
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && !!document.querySelector('[data-f=start]') && {FREE} && !sessionStorage.getItem('ccx-chat-left')")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_key_that_was_refused_is_not_put_away_after_a_change_either(served, tmp_path):
    b = _open(served, tmp_path)
    more = "(()=>{const w=document.getElementById('%s');w.value+='!';w.dispatchEvent(new Event('input'))})()"
    seen = "(()=>{dispatchEvent(new Event('pagehide'));return sessionStorage.getItem('ccx-chat-left')||''})()"
    try:
        b.evaluate(ASK % f"'use {KEY}'")
        b.wait_for(f"!!document.querySelector('#reply [data-f=notsecret]') && {FREE}")
        b.evaluate("document.querySelector('[data-f=takeout]').click()")
        assert KEY not in b.evaluate(seen)
        b.evaluate(more % "say")
        assert KEY not in b.evaluate(seen)
        b.evaluate("document.querySelector('[data-f=s4]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        b.evaluate("document.getElementById('words').value='use %s'" % KEY)
        b.evaluate(more % "words")
        b.evaluate("document.querySelector('[data-f=sendform]').click()")
        b.wait_for(f"!!document.querySelector('#jobForm [data-f=notsecret]') && {FREE}")
        b.evaluate(more % "words")
        assert KEY not in b.evaluate(seen)
        # begun anew it is kept again
        b.evaluate("(()=>{const s=document.getElementById('say');for(const v of ['','Fix the foo']){s.value=v;s.dispatchEvent(new Event('input'))}})()")
        assert "Fix the foo" in b.evaluate(seen) and KEY not in b.evaluate(seen)
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_plan_comes_back_as_picked_or_not_at_all(served, tmp_path, monkeypatch):
    b, say, who = _open(served, tmp_path), "document.getElementById('say')", "document.getElementById('who').innerText"
    off, call = "window.old===undefined && !document.getElementById('offline').hidden", served.api.api.call
    line = "document.querySelector('#reply .line').innerText"

    def silent(*names):
        monkeypatch.setattr(served.api.api, "call", lambda name, asked: call(name, asked) if names and name not in names else {"version": 1, "ok": False, "error": {"code": "server", "say": "no"}})
    try:
        b.evaluate("(()=>{document.getElementById('who').click();document.querySelector('[data-f=to-codex]').click()})()")
        b.evaluate(ASK % "'Fix the foo'")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
        # its plan does not come, twice: who was picked is still there, and is who does it
        silent("plan")
        for _ in range(2):
            b.evaluate(RELOAD)
            b.wait_for(f"{FRESH} && {say}.value==='Fix the foo' && !document.getElementById('toast').hidden && {FREE}")
            assert "Codex" in b.evaluate(who) and not b.evaluate("!!document.querySelector('#reply .card')")
        monkeypatch.setattr(served.api.api, "call", call)
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
        assert b.evaluate(line).startswith("Codex")
        # the text was changed while ccx was silent: the old plan is over
        silent()
        b.evaluate(RELOAD)
        b.wait_for(off)
        b.evaluate(f"(()=>{{const s={say};s.value='Fix the footer';s.dispatchEvent(new Event('input'))}})()")
        b.evaluate(RELOAD)
        b.wait_for(off)
        monkeypatch.setattr(served.api.api, "call", call)
        b.wait_for(f"!!document.querySelector('.item') && document.getElementById('offline').hidden && {FREE}")
        assert b.evaluate(say + ".value") == "Fix the footer" and not b.evaluate("!!document.querySelector('#reply .card')")
        b.evaluate("document.getElementById('box').requestSubmit()")
        b.wait_for(f"!!document.querySelector('[data-f=start]') && {FREE}")
        b.evaluate("document.querySelector('[data-f=start]').click()")
        b.wait_for("document.querySelector('#job h2')?.innerText.includes('Fix the footer')")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_ccx_took_is_not_put_away_as_unsent(served, tmp_path):
    b, seen = _open(served, tmp_path), "(()=>{dispatchEvent(new Event('pagehide'));return sessionStorage.getItem('ccx-chat-left')||''})()"
    slow = "(()=>{const real=fetch;window.fetch=async(u,o)=>{if(String(u).includes('%s')){window.asked=1;await new Promise(r=>{window.go=r})}return real(u,o)}})()"
    try:
        b.evaluate("document.querySelector('[data-f=s4]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=more]')")
        b.evaluate("document.querySelector('#job [data-f=more]').click()")
        b.evaluate("(()=>{const w=document.getElementById('words');w.value='shorter please';w.dispatchEvent(new Event('input'))})()")
        assert "shorter please" in b.evaluate(seen)
        b.evaluate(slow % "/look")                                                       # it was taken; what the page asks next is on its way
        b.evaluate("document.querySelector('[data-f=sendform]').click()")
        b.wait_for("window.asked===1")
        assert "shorter please" not in b.evaluate(seen)
        b.evaluate("(()=>{const w=document.getElementById('words');w.value+=' and blue';w.dispatchEvent(new Event('input'))})()")
        left = json.loads(b.evaluate(seen))
        assert [w for _, w in left["written"]] == [" and blue"]
        b.evaluate("window.go()")
        b.wait_for(FREE)
        # a key is refused after the text was changed: it is in there still
        b.evaluate(RELOAD)
        b.wait_for(f"{FRESH} && {FREE}")
        b.evaluate(slow % "/plan")
        b.evaluate(ASK % f"'use {KEY}'")
        b.wait_for("window.asked===1")
        b.evaluate("(()=>{const s=document.getElementById('say');s.value+='!';s.dispatchEvent(new Event('input'));window.go()})()")
        time.sleep(1)
        assert KEY not in b.evaluate(seen)
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_its_plan_first_also_asks_when_that_was_asked_for_before(served, tmp_path):
    b = _open(served, tmp_path)
    try:
        b.evaluate(ASK % "'Codex writes, no review. Fix the footer'")
        b.wait_for(f"!!document.querySelector('[data-f=first]') && {FREE}")
        api = served.api
        shown = api.call("plan", {"text": "Codex writes, no review. Fix the footer", "project": "p-shop"})["data"]
        plan = api.call("plan", {"text": "Codex writes, no review. Fix the footer", "project": "p-shop", "wish": {**shown["wish"], "tell_first": True}})["data"]["plan"]
        assert api.call("start", {"plan": plan["id"], "request_id": "other"})["ok"]
        b.evaluate("document.querySelector('[data-f=first]').click()")
        b.wait_for(f"!!document.querySelector('[data-f=same]') && {FREE}")
        assert b.evaluate("document.getElementById('say').value") != ""                  # nothing was started
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_was_heard_as_looking_only_can_be_made_a_change(served, tmp_path):
    b = _open(served, tmp_path)
    try:
        b.evaluate(ASK % "'Codex writes. Check the footer links'")
        b.wait_for(f"document.querySelector('#reply')?.innerText.includes('Changes no file.') && {FREE}")
        b.evaluate("document.querySelector('[data-f=write]').click()")
        b.wait_for(f"document.querySelector('#reply')?.innerText.includes('Changes files in shop-api') && {FREE}")
        assert b.evaluate("document.querySelector('#reply .line b').innerText") == "shop-api" and not b.evaluate("!!document.querySelector('[data-f=write]')")
        assert b.evaluate("document.querySelector('#reply .line').innerText").startswith("Codex")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_stopping_is_not_called_stopped(served, tmp_path, monkeypatch):
    """#2085"""
    answer = {}
    monkeypatch.setattr(chatdesk_sample.Sample, "_stop", lambda self, asked: {"stopped": [], "stopping": [], "failed": [], **answer})
    b = _open(served, tmp_path)
    try:
        for given, said in (({"stopping": ["s1"]}, "1 still stopping."), ({"stopped": ["s1", "s2"], "stopping": ["s3"]}, "Stopped 2. 1 still stopping."),
                            ({"stopped": ["s1"]}, "Stopped 1."), ({}, "Nothing was running."),
                            ({"failed": [{"job": "s1", "why": "bash (7) still runs."}]}, "bash (7) still runs.")):
            answer.clear()
            answer.update(given)
            b.evaluate("document.querySelector('#toast').textContent = ''; document.querySelector('[data-f=stopall]').click()")
            b.wait_for("!!document.querySelector('#toast').textContent")
            assert b.evaluate("document.querySelector('#toast').textContent") == said
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_did_not_work_out_is_not_called_finished(served, tmp_path, monkeypatch):
    row, look = chatdesk_sample.Sample._row, chatdesk_sample.Sample._look
    as_it_is = {"s4": {"state": "failed", "proof": "unfinished"}, "s5": {"in_folder": "no", "files": 1}, "s6": {"state": "needs_the_person", "proof": "unfinished"},
                "s3": {"stopping": True}, "s2": {"stopping": True}, "s1": {"need": "n-quota", "state": "failed", "can": ["accept", "go_on"]}}
    more = [{"id": "n-quota", "kind": "out_of_quota", "ask": "Nobody has quota left", "options": [], "job": "s1", "yourself": "type `ccx resume s1`"},
            {"id": "n-in", "kind": "sign_in", "ask": "Sign in", "options": [], "yourself": "codex login"}]

    def odd(self, j):
        new = {**row(self, j), **as_it_is.get(j["id"], {})}
        if j["id"] == "s6":
            new.pop("taken")
        return new
    monkeypatch.setattr(chatdesk_sample.Sample, "_row", odd)
    monkeypatch.setattr(chatdesk_sample.Sample, "_look", lambda self, asked: {**look(self, asked), "needs": more})
    b = _open(served, tmp_path)
    try:
        under = "[...document.querySelectorAll('.%s .item')].map(n=>n.dataset.f).sort().join()"
        assert (b.evaluate(under % "broken"), b.evaluate(under % "done"), b.evaluate(under % "needs")) == ("s4,s6", "s5", "s1")
        assert b.evaluate("document.querySelector('.broken .grouphead').innerText").split() == "Stopped or not right yet 2".split()
        assert "Still waits for you" in b.evaluate("document.querySelector('[data-f=s6]').innerText")
        assert "not in your project yet" in b.evaluate("document.querySelector('[data-f=s5]').innerText")
        assert "finished first" in b.evaluate("document.querySelector('[data-f=s3]').innerText") and "finished first" not in b.evaluate("document.querySelector('[data-f=s2]').innerText")
        # nobody had quota: going on is one click here too, and the one to click first
        b.evaluate("document.querySelector('[data-f=s1]').click()")
        b.wait_for("!!document.querySelector('#job [data-f=goon]')")
        assert b.evaluate("[...document.querySelectorAll('#job .primary')].map(n=>n.dataset.f).join()") == "goon"
        # one thing waits and has no job: "1", not "1 00"
        monkeypatch.setattr(chatdesk_sample.Sample, "_look", lambda self, asked: {**look(self, asked), "jobs": [], "needs": more[1:]})
        b.call("Page.reload")
        b.wait_for("!!document.querySelector('.needs .grouphead') && !document.querySelector('.item')")
        assert b.evaluate("document.querySelector('.needs .grouphead').innerText").split()[-1] == "1"
        assert re.sub(r"\D", "", b.evaluate("document.querySelector('.needs .grouphead').innerText")) == "1"
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_what_to_heed_is_shown_while_it_waits_for_an_answer_too(served, tmp_path, monkeypatch):
    look, one = chatdesk_sample.Sample._look, chatdesk_sample.Sample._job
    monkeypatch.setattr(chatdesk_sample.Sample, "_look", lambda self, asked: {**look(self, asked), "needs": [
        {"id": "n-ask", "kind": "question", "ask": "Which one?", "options": [], "job": "s1"}]})
    monkeypatch.setattr(chatdesk_sample.Sample, "_job", lambda self, asked: (
        lambda d: {**d, "job": {**d["job"], "need": "n-ask", "state": "needs_the_person"}, "heed": "a note is damaged\nput it back"})(one(self, asked)))
    b = _open(served, tmp_path)
    try:
        b.evaluate("document.querySelector('[data-f=s1]').click()")
        b.wait_for("!!document.querySelector('#job .ask')")
        assert b.evaluate("[...document.querySelectorAll('#job .proof.warm div')].map(n=>n.innerText).join('|')") == "a note is damaged|put it back"
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_a_page_whose_ccx_is_gone_says_what_to_do(served, tmp_path, monkeypatch):
    news = chatdesk_sample.Sample._changes
    monkeypatch.setattr(chatdesk_sample.Sample, "_changes", lambda self, asked: news(self, {**asked, "wait": .5}))
    b = _open(served, tmp_path)
    try:
        b.evaluate("(()=>{const now=performance.now.bind(performance);window.ahead=0;performance.now=()=>now()+window.ahead;"
                   "window.fetch=async()=>{throw new Error('gone')}})()")
        b.wait_for("document.getElementById('offline').innerText.includes('Trying again')")
        # it does answer, only not well: opening the page again would not help
        b.evaluate("window.ahead=30000;window.gone=window.fetch;window.fetch=async()=>new Response('{}',{status:500})")
        time.sleep(2)
        assert "Trying again" in b.evaluate("document.getElementById('offline').innerText")
        b.evaluate("window.fetch=window.gone")
        b.wait_for("document.getElementById('offline').innerText.includes('open the page again')")
    finally:
        b.close()


def test_a_question_that_is_undone_has_no_result_to_count():
    """#2030: its first try was there to be undone, and the page got no answer."""
    demo = Demo()
    job = next(j for j in demo("look")["jobs"] if j["id"] == "s1")
    assert "0 file" in demo("undo", job="s1", seen=job["rev"])["done"]["confirm"]["say"]


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_an_ended_job_tells_when_it_ended_also_after_an_update(served, tmp_path, monkeypatch):
    row, look = chatdesk_sample.Sample._row, chatdesk_sample.Sample._look

    def after_an_update(self, j):                        # the first look by a new version of ccx: it finds a change in every job
        new = {**row(self, j), "changed_at": self.now()}
        if j["id"] == "s6":                               # gone on with today, and it did not start: settings want a look first
            new.update(state="needs_the_person", lane="needs_you", need="n-look")
            del new["ended_at"]
        return new

    def with_it(self, asked):
        out = look(self, asked)
        return {**out, "needs": [*out["needs"], {"id": "n-look", "kind": "look", "ask": "Look first", "options": [], "job": "s6", "since": self.now() - 630}]}
    monkeypatch.setattr(chatdesk_sample.Sample, "_row", after_an_update)
    monkeypatch.setattr(chatdesk_sample.Sample, "_look", with_it)
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path.parent / (tmp_path.name + "-browser"))
    try:
        b.call("Page.navigate", {"url": served.url})
        b.wait_for("!!document.querySelector('[data-f=s4]')")
        b.evaluate("document.documentElement.lang === 'en' || document.getElementById('lang').click()")
        b.wait_for("document.querySelector('[data-f=s4] .side')?.innerText.includes('ago')")
        side = {i: b.evaluate(f"document.querySelector('[data-f={i}] .side').innerText").split(" · ")[-1] for i in ("s1", "s2", "s4", "s5", "s6")}
        assert side.pop("s1") in ("2 min ago", "3 min ago", "4 min ago") and side == {"s2": "just now", "s4": "1 h ago", "s5": "2 h ago", "s6": "10 min ago"}
        b.evaluate("document.querySelector('[data-f=s5]').click()")
        b.wait_for("!!document.querySelector('#job .jobhead + p')")
        assert b.evaluate("document.querySelector('#job .jobhead + p').innerText").split("\n")[0].endswith("2 h ago")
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
