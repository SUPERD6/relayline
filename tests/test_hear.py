"""ccx/hear.py: what a sentence asks for besides the task. A name is an order only where the words say so; the rest is asked."""
import pytest

from ccx.hear import choices, hear, pick, understand


def _said(text):
    got = hear(text)
    w = got["wish"]
    return {**{k: v for k, v in w.items() if k not in ("task", "to", "reviewer")}, **{k: w[k]["agent"] for k in ("to", "reviewer") if k in w},
            **({"model": w["to"]["model"]} if "model" in w.get("to", {}) else {}), **({"ask": got["ask"]["about"]} if got["ask"] else {})}


@pytest.mark.parametrize("text, heard", [
    ("给登录页加一个记住我的勾选框，Codex 写 Claude 审", {"to": "codex", "reviewer": "claude"}),
    ("用 Codex 给设置页加深色模式，写完给 Claude 看看", {"to": "codex", "reviewer": "claude"}),
    ("支付这块让 codex 干，干完了 claude 过一遍", {"to": "codex", "reviewer": "claude"}),
    ("你让 Codex 去把那个登录页的 bug 修了呗，修完以后让 Claude 帮我瞅一眼有没有问题", {"to": "codex", "reviewer": "claude"}),
    ("Gemini 做，Codex 检查，改导航栏颜色", {"to": "antigravity", "reviewer": "codex"}),
    ("把 Claude 换成 Codex 来做这个导出功能", {"to": "codex", "not_these": ["claude"]}),
    ("Have Codex fix the login bug and let Claude review it", {"to": "codex", "reviewer": "claude"}),
    ("Fix the export button. Codex writes, Claude reviews.", {"to": "codex", "reviewer": "claude"}),
    ("I want Codex on this: fix the export button", {"to": "codex"}),
    ("use opus to refactor the parser, no review", {"to": "claude", "model": "opus", "no_review": True}),
    ("让 Codex 审一下 app.py", {"to": "codex"}),                              # reviewing is the job itself
    ("别用 Codex，把 README 翻成英文", {"not_these": ["codex"]}),
    ("不要再让 Codex 碰支付模块了，修一下导出", {"not_these": ["codex"]}),
    ("don't use Codex, rewrite the readme", {"not_these": ["codex"]}),
    ("分工做：把支付模块换成新接口", {"split": True}),
    ("这次要快，修一下首页报错", {"pace": "fast"}),
    ("先说说你打算怎么改结算页", {"tell_first": True}),
])
def test_an_order_is_heard(text, heard):
    assert _said(text) == heard


@pytest.mark.parametrize("text", [
    "把首页加载弄快一点", "修一下 Codex 的日志解析", "给 Claude 适配器加个超时", "看看 codex_log.py 为什么报错", "修一下昨天 Codex 写的那段代码",
    "加一个不用审查就能发布的开关", "add a switch to publish without review", "fix what Codex wrote yesterday",
])
def test_words_of_the_task_are_not_orders(text):
    got = hear(text)
    assert not {"to", "reviewer", "not_these", "no_review", "pace", "split"} & got["wish"].keys() and got["wish"]["task"] == text


@pytest.mark.parametrize("text, about", [
    ("Codex 或者 Claude 都行，修导出按钮", "unclear"), ("Codex 和 Claude 写，修导出按钮", "unclear"), ("Claude 来写 Claude 审，修登录", "same"),
    ("让 Kimi 写个脚本", "unknown"), ("让 Codex 写，Claude 审", "task"),
])
def test_what_is_not_clear_is_asked_back(text, about):
    assert hear(text)["ask"]["about"] == about


def test_the_task_is_what_is_left_without_who_does_it():
    assert hear("让 Codex 重构支付模块，Claude 审")["wish"]["task"] == "重构支付模块"
    assert hear("让 Codex 写前端，让 Claude 写后端，分工做")["wish"]["with"] == [{"agent": "codex"}, {"agent": "claude"}]


def test_a_click_beside_a_question_does_not_answer_another_one():
    text = "Codex 或者 Claude 都行，修导出按钮"
    assert understand(text, {"split": False})["ask"]["about"] == "unclear"
    assert understand(text, {"to": {"agent": "codex"}})["ask"]["agents"] == ["codex", "claude"]


def test_the_one_who_reviews_is_never_dropped_in_silence():
    whole = {"task": "修登录", "to": {"agent": "claude"}, "reviewer": {"agent": "claude"}}
    got = understand("修登录，Codex 写，Claude 审", whole)
    assert got["ask"]["about"] == "same" and "no_review" not in got["wish"]
    assert choices(got["wish"], got["ask"], ["claude", "codex", "antigravity"]) == ["review:codex", "review:antigravity", "no_review"]


def test_every_answer_to_a_question_settles_it():
    for text in ("Codex 或者 Claude 都行，修导出按钮", "Claude 来写 Claude 审，修登录", "让 Kimi 写个脚本", "Codex 审，Claude 也审，修登录"):
        got = hear(text)
        offered = choices(got["wish"], got["ask"], ["claude", "codex", "antigravity"])
        assert offered
        for key in offered:
            assert understand(text, pick(got["wish"], key))["ask"] is None, (text, key)
    for key in ("do", "do:", "do:kimi", "any:claude", "delete", ""):
        with pytest.raises(ValueError):
            pick({"task": "x"}, key)
