"""ccx/hear.py: what a sentence asks for besides the task. Only set phrases at the beginning of a clause are orders; a name
anywhere else is asked about, and the task keeps the person's own words."""
import time

import pytest

from ccx.hear import choices, hear, pick, understand

AGENTS = ["claude", "codex", "antigravity"]


def _said(text):
    got = hear(text)
    w = got["wish"]
    return {**{k: v for k, v in w.items() if k not in ("task", "to", "reviewer")}, **{k: w[k]["agent"] for k in ("to", "reviewer") if k in w},
            **({"model": w["to"]["model"]} if "model" in w.get("to", {}) else {}), **({"ask": [a["about"] for a in got["asks"]]} if got["asks"] else {})}


BOTH = {"to": "codex", "reviewer": "claude"}


@pytest.mark.parametrize("text, heard, task", [
    ("给登录页加一个记住我的勾选框，Codex 写 Claude 审", BOTH, "给登录页加一个记住我的勾选框"),
    ("用 Codex 给设置页加深色模式，写完给 Claude 看看", BOTH, "给设置页加深色模式"),
    ("支付这块让 codex 干，干完了 claude 过一遍", BOTH, "支付这块"),
    ("你让 Codex 去把那个登录页的 bug 修了呗，修完以后让 Claude 帮我瞅一眼有没有问题", BOTH, "把那个登录页的 bug 修了呗"),
    ("Claude 审 Codex 写，改一下价格显示", BOTH, "改一下价格显示"),
    ("请 Claude 把关，Codex 负责改登录页", BOTH, "改登录页"),
    ("Have Codex fix the login bug and let Claude review it", BOTH, "fix the login bug"),
    ("Fix the export button. Codex writes, Claude reviews.", BOTH, "Fix the export button."),
    ("let codex do it, claude reviews: fix footer", BOTH, "fix footer"),
    ("Gemini 做，Codex 检查，改导航栏颜色", {"to": "antigravity", "reviewer": "codex"}, "改导航栏颜色"),
    ("把 Claude 换成 Codex 来做这个导出功能", {"to": "codex", "not_these": ["claude"]}, "做这个导出功能"),
    ("I want Codex on this: fix the export button", {"to": "codex"}, "fix the export button"),
    ("Ask Codex why the build fails", {"to": "codex"}, "why the build fails"),
    ("use opus to refactor the parser, no review", {"to": "claude", "model": "opus", "no_review": True}, "refactor the parser"),
    ("I'd rather not have Claude touch this, let Codex fix the header", {"to": "codex", "not_these": ["claude"]}, "fix the header"),
    # reviewing, or what another one wrote, is the job itself
    ("让 Codex 审一下 app.py", {"to": "codex"}, "审一下 app.py"),
    ("让 Claude 审一下 Codex 写的代码", {"to": "claude"}, "审一下 Codex 写的代码"),
    ("Have Claude review what Codex wrote", {"to": "claude"}, "review what Codex wrote"),
    ("Codex 写的登录页有 bug，让 Claude 修", {"to": "claude"}, "Codex 写的登录页有 bug"),
    # a no
    ("别用 Codex，把 README 翻成英文", {"not_these": ["codex"]}, "把 README 翻成英文"),
    ("不要再让 Codex 碰支付模块了，修一下导出", {"not_these": ["codex"]}, "修一下导出"),
    ("Use anyone but Codex to fix the footer", {"not_these": ["codex"]}, "fix the footer"),
    ("别让 Claude 写，Claude 审就行，修登录", {"reviewer": "claude"}, "修登录"),
    ("让 Claude 别动数据库，只改前端", {"to": "claude"}, "别动数据库，只改前端"),
    # nobody named
    ("分工做：把支付模块换成新接口", {"split": True}, "把支付模块换成新接口"),
    ("这次要快，修一下首页报错", {"pace": "fast"}, "修一下首页报错"),
    ("先说说你打算怎么改结算页", {"tell_first": True}, "先说说你打算怎么改结算页"),
])
def test_an_order_is_heard_and_the_rest_is_the_task(text, heard, task):
    assert _said(text) == heard and hear(text)["wish"]["task"] == task


@pytest.mark.parametrize("text", [
    "把首页加载弄快一点", "修一下 Codex 的日志解析", "给 Claude 适配器加个超时", "看看 codex_log.py 为什么报错", "修一下昨天 Codex 写的那段代码", "修一下 Claude 别名的解析",
    "加一个不用审查就能发布的开关", "add a switch to publish without review", "fix what Codex wrote yesterday", "菜单加三项：发布，撤回，不用审查", "加个「用 Claude 登录」的按钮",
    "Add three buttons: approve, reject and skip review", "Make the homepage clean, simple and fast", "If the file exists then skip it", "这个报错：\nfoo(a,b)\n  then  bar",
])
def test_words_of_the_task_are_not_orders(text):
    assert hear(text) == {"wish": {"task": text}, "asks": []}


@pytest.mark.parametrize("text", [
    "Codex 或者 Claude 都行，修导出按钮", "Codex 和 Claude 写，修导出按钮", "Compare Codex and Claude", "Nobody except Claude should touch billing, fix the rounding", "除了 Claude 谁都别动计费，修一下小数",
    "加一个按钮，点一下就让 Codex 跑测试", "写个脚本，每天晚上让 Claude 整理日志", "Build a script to have Codex fix lint errors nightly", "加一个开关，不让 Codex 联网", "把文档里的 Claude 换成 Codex",
    "Codex 改动太大了，帮我还原", "Codex writes files to the wrong folder", "Claude must not touch the API, just fix the CSS",
])
def test_a_name_that_is_not_clear_is_asked_about_and_the_text_stays_whole(text):
    assert _said(text) == {"ask": ["unclear"]} and hear(text)["wish"]["task"] == text


def _walk(text, first=0, wish=None):
    """Answer each question with one of its options until none is left."""
    got, asked = understand(text, wish), []
    while got["ask"] and (offered := choices(got["wish"], got["ask"], AGENTS)):
        asked.append(got["ask"]["about"])
        assert len(asked) < 6, text
        got = understand(text, got["wish"], offered[first if len(asked) == 1 else 0])
    return asked, got


def test_every_question_is_asked_one_after_the_other():
    asked, got = _walk("让 Kimi 写，Qwen 审，修登录")
    assert asked == ["unknown", "unknown"] and got == {"wish": {"task": "修登录", "to": {"agent": "claude"}, "reviewer": {"agent": "codex"}}, "ask": None}
    asked, got = _walk("分工做，Codex 写前端，Claude 写后端，Claude 审")
    assert asked == ["several"] and got["wish"] == {"split": True, "task": "Codex 写前端，Claude 写后端", "to": {"agent": "codex"}, "reviewer": {"agent": "claude"}}
    asked, got = _walk("让 Kimi 写")
    assert asked == ["unknown"] and got["ask"]["about"] == "task"                # still nothing said to do


def test_every_offered_answer_leads_on():
    for text in ("Codex 或者 Claude 都行，修导出按钮", "Claude 来写 Claude 审，修登录", "让 Kimi 写个脚本", "Codex 审，Claude 也审，修登录", "不用 Claude 审了，直接改导航栏",
                 "别让 Codex 写，用 Codex，修登录"):
        got = understand(text)
        for i in range(len(choices(got["wish"], got["ask"], AGENTS))):
            assert _walk(text, first=i)[1]["ask"] is None, (text, i)
    for key in ("do", "do:", "do:kimi", "any:claude", "split:claude,codex", "delete", ""):
        with pytest.raises(ValueError):
            pick({"task": "x"}, key)
    for picked in ("x/do:codex", "do:codex", "0/delete"):
        with pytest.raises(ValueError):
            understand("修登录", {"task": "修登录"}, picked)


def test_what_was_clicked_wins_and_answers_only_what_it_is_about():
    text = "Codex 或者 Claude 都行，修导出按钮"
    assert understand(text, {"split": False})["ask"]["about"] == "unclear"
    assert understand(text, {"to": {"agent": "codex"}})["ask"]["agents"] == ["codex", "claude"]
    assert understand("修登录，Codex 写", {"to": {"agent": "claude"}})["wish"]["to"] == {"agent": "claude"}
    got = understand("让 Kimi 写，修登录", {"task": "修登录", "to": {"agent": "claude"}}, "0/do:codex")       # clicked after the answer
    assert got["wish"]["to"] == {"agent": "claude"}


def test_the_one_who_reviews_is_never_dropped_in_silence():
    whole = {"task": "修登录", "to": {"agent": "claude"}, "reviewer": {"agent": "claude"}}
    got = understand("修登录，Codex 写，Claude 审", whole)
    assert got["ask"]["about"] == "same" and "no_review" not in got["wish"]
    assert choices(got["wish"], got["ask"], AGENTS) == ["same/review:codex", "same/review:antigravity", "same/no_review"]


def test_a_long_text_does_not_hold_the_page_up():
    for text in ("嗯" * 8000, "写完以后" * 2000 + "Codex", " " * 7990 + "Codex x", "让 Codex" + " " * 7900 + "y", "Codex 写 " * 900, "x. " * 2600, "不要再" * 2600 + "Codex"):
        began = time.perf_counter()
        hear(text)
        assert time.perf_counter() - began < 10, text[:20]                       # about one second; without a bound it was minutes
