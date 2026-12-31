"""ccx/chatdesk_hear.py: what a sentence asks for besides the task. A clause that says nothing else is an order; a name
anywhere else is asked about, and the task keeps the person's own words."""
import itertools
import time

import pytest

from ccx.chatdesk_hear import choices, hear, pick, question, understand

AGENTS = ["claude", "codex", "antigravity"]


def _said(text):
    got = hear(text)
    w = got["wish"]
    return {**{k: v for k, v in w.items() if k not in ("task", "to", "reviewer")}, **{k: w[k]["agent"] for k in ("to", "reviewer") if k in w},
            **({"model": w["to"]["model"]} if "model" in w.get("to", {}) else {}), **({"ask": [a["about"] for a in got["asks"]]} if got["asks"] else {})}


BOTH = {"to": "codex", "reviewer": "claude"}


@pytest.mark.parametrize("text, heard, task", [
    # a clause of its own is an order, and is left out of the task
    ("给登录页加一个记住我的勾选框，Codex 写 Claude 审", BOTH, "给登录页加一个记住我的勾选框"),
    ("把登录改成手机号，codex来写，claude来审，先出方案", {**BOTH, "tell_first": True}, "把登录改成手机号，先出方案"),
    ("登录页要改，Codex 写，Claude 审，记得加测试", BOTH, "登录页要改，记得加测试"),
    ("Claude 审 Codex 写，改一下价格显示", BOTH, "改一下价格显示"),
    ("Fix the export button. Codex writes, Claude reviews.", BOTH, "Fix the export button."),
    ("let codex do it, claude reviews: fix footer", BOTH, "fix footer"),
    ("Gemini 做，Codex 检查，改导航栏颜色", {"to": "antigravity", "reviewer": "codex"}, "改导航栏颜色"),
    ("修一下导出，用 Codex", {"to": "codex"}, "修一下导出"),
    ("用「Codex」写，修登录", {"to": "codex"}, "修登录"),
    ("别用 Codex，把 README 翻成英文", {"not_these": ["codex"]}, "把 README 翻成英文"),
    ("请别用 Codex，重构支付模块", {"not_these": ["codex"]}, "重构支付模块"),
    ("don't use Codex, rewrite the readme", {"not_these": ["codex"]}, "rewrite the readme"),
    ("Migrate the DB. Don't let Gemini touch it. Codex does it and Claude reviews.", {**BOTH, "not_these": ["antigravity"]}, "Migrate the DB."),
    ("别让 Claude 写，Claude 审就行，修登录", {"reviewer": "claude", "ask": ["who"]}, "修登录"),
    # at the beginning, with the task behind it: heard, and stays in the task
    ("你让 Codex 去把那个登录页的 bug 修了呗，Claude 审", BOTH, "你让 Codex 去把那个登录页的 bug 修了呗"),
    ("用 Codex 给设置页加深色模式，写完给 Claude 看看", BOTH, "用 Codex 给设置页加深色模式"),
    ("use opus to refactor the parser, no review", {"to": "claude", "model": "opus", "no_review": True}, "use opus to refactor the parser"),
    ("Claude 写，不用审。照附上的截图加一个按钮，别的不改。", {"to": "claude", "no_review": True}, "照附上的截图加一个按钮，别的不改。"),
    ("修好导出按钮，不用审了，这次要快", {"no_review": True, "pace": "fast"}, "修好导出按钮，这次要快"),
    ("改首页标题，不用审。再改页脚", {"no_review": True}, "改首页标题，再改页脚"),
    ("让 Codex 审一下 app.py", {"to": "codex"}, "让 Codex 审一下 app.py"),
    ("让 Codex 改登录页，谢谢", {"to": "codex"}, "让 Codex 改登录页，谢谢"),
    ("让 Codex 检查一下代码", {"to": "codex"}, "让 Codex 检查一下代码"),
    ("Have Claude review the changes", {"to": "claude"}, "Have Claude review the changes"),
    ("让 Claude 用 opus 改登录页", {"to": "claude", "model": "opus"}, "让 Claude 用 opus 改登录页"),
    ("让 Codex 把登录页改了，用 gpt-5-mini", {"to": "codex", "model": "gpt-5-mini"}, "让 Codex 把登录页改了"),
    ("用 GPT 6.3-astra 写，修登录", {"to": "codex", "model": "gpt-6.3-astra"}, "修登录"),
    ("让gpt5审一下登录页", {"to": "codex", "model": "gpt-5"}, "让gpt5审一下登录页"),
    ("用 claude-opus-5-6 写，修登录", {"to": "claude", "model": "opus-5-6"}, "修登录"),
    ("分工：Codex 写，Claude 审，修登录", BOTH, "修登录"),
    ("让 Claude 把把关，改首页标题", {"reviewer": "claude"}, "改首页标题"),
    ("用 astra 改首页标题", {"to": "codex", "model": "astra"}, "用 astra 改首页标题"),
    ("别用 CC，改首页标题", {"not_these": ["claude"]}, "改首页标题"),
    ("改首页标题，不用审，谢谢", {"no_review": True}, "改首页标题，谢谢"),
    # nobody named
    ("分工做：把支付模块换成新接口", {"split": True}, "分工做：把支付模块换成新接口"),
    ("这次要快，修一下首页报错", {"pace": "fast"}, "这次要快，修一下首页报错"),
    ("先说说你打算怎么改结算页", {"tell_first": True}, "先说说你打算怎么改结算页"),
])
def test_an_order_is_heard_and_the_rest_is_the_task(text, heard, task):
    assert _said(text) == heard and hear(text)["wish"]["task"] == task


@pytest.mark.parametrize("text", ["新用户发帖，不用审，直接发出去", "1. 新用户发帖\n2. 不用审\n3. 直接发出去", "- 改标题\n- 不用审", "New users post, no review, it goes out at once"])
def test_no_review_in_the_middle_of_the_task_is_asked_about(text):
    got = understand(text)
    assert got["wish"] == {"task": text} and got["ask"]["about"] == "no_review"
    assert understand(text, got["wish"], got["ask"]["n"] + "/no_review") == {"wish": {"task": text, "no_review": True}, "ask": None}
    assert understand(text, got["wish"], got["ask"]["n"] + "/as_said") == {"wish": {"task": text}, "ask": None}
    assert understand(text, {"reviewer": {"agent": "claude"}})["ask"] is None                      # clicked: nothing to ask


@pytest.mark.parametrize("text", [
    "把首页加载弄快一点", "修一下 Codex 的日志解析", "给 Claude 适配器加个超时", "看看 codex_log.py 为什么报错", "修一下昨天 Codex 写的那段代码", "修一下 Claude 别名的解析",
    "加一个不用审查就能发布的开关", "add a switch to publish without review", "fix what Codex wrote yesterday", "加个「用 Claude 登录」的按钮", "加个按钮「Codex 写，Claude 审」",
    "Add three buttons: approve, reject and skip review", "Make the homepage clean, simple and fast", "If the file exists then skip it", "这个报错：\nfoo(a,b)\n  then  bar", "Write a haiku about spring", "把提示语改成提交成功，谢谢", "This function is too long, split it up", "长单词整个换行，不要拆开", "Make the export finish, as fast as possible", "Fix the cursor position",
    "先说一下背景，登录页用的是旧框架，帮我升级",
])
def test_words_of_the_task_are_not_orders(text):
    got = hear(text)
    assert got["wish"] == {"task": text} and got["asks"] == [] and bool(got.get("in_task")) == any(n in text for n in ("codex_log", "haiku", "Codex 的日志", "Claude 适", "Codex 写的那段", "Claude 别名", "Codex wrote"))


@pytest.mark.parametrize("text", [
    "Codex 或者 Claude 都行，修导出按钮", "Compare Codex and Claude", "Nobody except Claude should touch billing, fix the rounding", "除了 Claude 谁都别动计费，修一下小数",
    # a no that is not heard as a no
    "Fix the footer, no need for Codex to do it", "要不用 Codex 吧，修登录", "要不要让 Codex 来做？修登录", "让 Codex 别写了，改一下首页", "Have Codex stay out of this, fix the header",
    "Don't let Codex touch the tests, have it fix the header", "不要再让 Codex 碰支付模块了，修一下导出", "让 Claude 别动数据库，只改前端",
    # a name that is a part of what is wanted
    "Show a badge when Claude reviews", "Let Claude users sign in with a passkey", "Use Claude as the default model in settings", "找 Claude 相关的代码，都删掉", "Codex 上下文太长，压缩一下",
    "Codex 实现有问题，重写一下", "页脚加一句本站由 Claude 开发", "Codex 检查更新失败，修一下", "When a ticket comes in, let Codex handle it, and post the answer", "每次提交，让 Claude 审",
    "加三个按钮：发布，撤回，Claude 审", "加一个按钮，点一下就让 Codex 跑测试", "Build a script to have Codex fix lint errors nightly", "把文档里的 Claude 换成 Codex", "Codex 改动太大了，帮我还原",
    "让 Claude 调用超时后自动重试", "让 Codex 加载更快", "让 Codex 更新提示只弹一次", "用 Codex 修改后的版本覆盖主分支", "用 Claude 翻译后的文案更新页面", "让 Claude 给每条评论自动打分",
    "Let Codex review comments show up inline", "Let Codex handle the ticket when it comes in", "Have Claude review what Codex wrote", "让 Claude 检查一下结果，改首页标题", "Have Claude review the result. Fix the footer.", "让 Claude 把关质量，改首页标题",
    "fix the login page with opus", "修登录页，最好用 opus",
])
def test_a_name_that_is_not_clear_is_asked_about_and_the_text_stays_whole(text):
    got = _said(text)
    assert set(got) == {"ask"} and set(got["ask"]) == {"unclear"} and hear(text)["wish"]["task"] == text


@pytest.mark.parametrize("text", ["Add buttons Approve, Reject, Skip review", "菜单加三项：发布，撤回，不用审查"])
def test_no_review_in_a_list_is_asked_about(text):
    assert _said(text) == {"ask": ["no_review"]} and hear(text)["wish"]["task"] == text


@pytest.mark.parametrize("text", ["修登录，不需要 Claude 审", "修登录，跳过 Claude 审", "Codex 写，不用 Claude 审，修登录", "Fix the footer, skip Claude review"])
def test_who_is_not_to_review_does_not_and_no_answer_loses_that(text):
    got = understand(text)
    offered = choices(got["wish"], got["ask"], AGENTS)
    assert got["ask"]["part"] == "review" and "0/no_review" in offered
    for key in offered:
        wish = understand(text, got["wish"], key)["wish"]
        assert wish.get("no_review") or wish["reviewer"]["agent"] != "claude"


def test_a_model_that_was_named_is_kept():
    wish = hear("Codex 写，Opus 审，改登录")["wish"]
    assert wish["reviewer"] == {"agent": "claude", "model": "opus"}
    got = understand("Opus 写，Sonnet 审，重构登录")
    assert got == {"wish": {"task": "重构登录", "to": {"agent": "claude", "model": "opus"}, "reviewer": {"agent": "claude", "model": "sonnet"}}, "ask": None}    # ccx asks about that
    assert "0/do:claude/opus" in choices({}, understand("I'd like Opus for this, fix the header")["ask"], AGENTS)
    for text in ("让 Claude 改登录页，最好用 Opus", "Have Claude fix the login page with opus"):
        got = understand(text)
        assert got["wish"]["to"] == {"agent": "claude"} and choices(got["wish"], got["ask"], AGENTS) == ["0/do:claude/opus", "0/not:claude", "0/as_said"]
        assert understand(text, got["wish"], "0/do:claude/opus") == {"wish": {**got["wish"], "to": {"agent": "claude", "model": "opus"}}, "ask": None}
    assert _said("别用 Opus，修登录") == {"ask": ["unclear"]}                                # that is not all of Claude


def test_the_reviewer_is_not_made_the_doer():
    for text in ("让 Claude 把代码审一遍，改首页标题", "让 Claude 把好关，改首页标题", "Codex 写，让 Claude 把代码审一遍，修登录", "让 Claude 把代码review一下，改首页标题",
                 "Codex 写，让 Claude 把代码review一遍，修登录", "让 Claude 给代码做个review，改首页标题", "让 Claude 把代码复核一遍，改首页标题", "让 Claude 把代码审一遍 改首页标题", "Have Claude review the result. Fix the footer."):
        got = understand(text)
        assert got["wish"].get("to") != {"agent": "claude"} and "0/review:claude" in choices(got["wish"], got["ask"], AGENTS), text
    assert _said("让 Claude 把代码审一遍") == {"to": "claude"}                                 # nothing else to do: that is the job


def test_a_change_of_mind_can_be_followed():
    for text in ("修登录，Codex 写，Claude 审，让它支持手机号", "让 Codex 把首页标题改短，换个颜色", "让 Codex 把首页标题改短，换成别的颜色", "让 Codex 把首页改了，让别人也看得到"):       # "it" is the page
        assert not hear(text)["asks"], text
    for text in ("让 Codex 把登录页改了，算了别用它了", "Have Codex fix the footer. Actually use another one.", "让 Codex 把登录页改了，还是换个 AI 吧", "让 Codex 把登录页改了，换个模型吧", "让 Codex 把登录页改了，还是换别家吧", "让 Codex 把登录页改了，换别的来做", "让 Codex 把登录页改了，换吧",
                 "让 Codex 把登录页改了，还是换成别的 AI 吧", "让 Codex 把登录页改了，还是让别家来做吧",
                 "Have Codex fix the footer. Use a different one instead."):
        got = understand(text)
        assert got["ask"]["about"] == "changed" and choices(got["wish"], got["ask"], AGENTS) == ["0/not:codex", "0/as_said"], text
    assert _said("Claude 审，改首页标题，不用审了") == {"reviewer": "claude", "ask": ["no_review"]}
    assert hear("Claude 审，改首页标题，不用审了")["wish"]["task"] == "改首页标题，不用审了"       # it is asked about, so it stays
    text = "Claude 审，改首页标题，算了不用 Claude 审了"
    got = understand(text)
    assert got["ask"]["about"] == "unclear" and "0/no_review" in choices(got["wish"], got["ask"], AGENTS)
    text = "别用 Codex，改首页标题，算了还是用 Codex 吧"
    assert understand(text, understand(text)["wish"], "0/do:codex")["wish"] == {"task": "改首页标题，算了还是用 Codex 吧", "to": {"agent": "codex"}}
    for text in ("Codex 写，还是 Claude 写吧，修登录", "让 Codex 把活停了，改用 Claude"):
        got = understand(text)
        assert got["wish"]["to"] == {"agent": "codex"} and "0/do:claude" in choices(got["wish"], got["ask"], AGENTS)
        assert understand(text, got["wish"], "0/do:claude")["wish"]["to"] == {"agent": "claude"}
    got = understand("让 Codex 把登录页改了，Kimi 也来写")
    assert got["ask"]["about"] == "unknown" and "0/any" in choices(got["wish"], got["ask"], AGENTS)      # not passed over because Codex is there


# every way of putting it: heard, or asked back; never passed over
_CALLED = {**dict.fromkeys(("Claude", "claude", "Claude Code", "克劳德"), ("claude", "")), **dict.fromkeys(("Opus", "opus", "Claude Opus", "claude 的 opus"), ("claude", "opus")), "claude-4.5": ("claude", "4.5"),
           "Sonnet 5": ("claude", "sonnet-5"), "claude-opus-4-6": ("claude", "opus-4-6"), **dict.fromkeys(("Codex", "codex", "codex-cli", "ChatGPT", "GPT"), ("codex", "")), "gpt5": ("codex", "gpt-5"),
           "GPT-6.3-astra": ("codex", "gpt-6.3-astra"), "ChatGPT5": ("codex", "gpt-5"), "Gemini": ("antigravity", ""), "gemini 3 pro": ("antigravity", "3-pro"), "Antigravity": ("antigravity", ""), "反重力": ("antigravity", "")}
_BEHIND = ("", " 模型", " CLI", " 的", " model", " 来", " 吧", "这个模型")
_USE = ("用 {} 改首页标题", "让 {} 改登录页", "改首页标题，用 {}", "改首页标题，最好用 {}", "首页标题错了，请{}改一下", "改首页标题 用 {}", "Use {} to fix the footer", "Use the {} to fix the footer", "Fix the footer with {}", "Have {} fix the footer",
        "Fix the footer. Use {}.", "fix the footer using {}", "把首页标题改了，换成 {}", "I'd rather use {}, fix the footer", "Codex 写，还是用 {}，修登录", "改标题，{}写", "能不能让{}来改标题")
_BAN = ("别用 {}，改首页标题", "改首页标题，别用 {}", "改首页标题，不要用 {}", "改首页标题，算了别用 {} 了", "Don't use {}, fix the footer", "Don't use the {}, fix the footer", "Fix the footer. Actually don't use {}.", "不用 {} 了，改首页标题", "fix the footer, no {}",
        "用 {0} 改首页标题，算了别用 {0} 了", "让 {0} 把首页标题改了，还是别让 {0} 来了", "Have {0} fix the footer. Actually don't use {0}.", "别再让 {} 碰了，改首页标题", "千万别用 {}，改首页标题", "please avoid using {}, fix the footer", "never let {} touch it, fix the footer")
_ELSE = ("{} 额度快用完了，改首页标题", "省点 {} 的额度，改首页标题", "{} quota is almost gone, fix the footer", "{} 登录失效了，改首页标题", "{}先别用，改首页标题", "{} 的就别用了，改首页标题", "avoid {} models, fix the footer",
         "Fix the footer with the {}", "I want the {}, fix the footer", "Let the {} do it, fix the footer", "改首页标题，要 {}", "改首页标题，{}就行", "换个 {} 来改首页标题", "Use a {} for this, fix the header", "修一下 {} 的日志", "看看 {} 写的那段代码",
         "{} 审的时候看仔细点，改首页标题", "{} is slow today, fix the footer", "What {} wrote is broken, fix it", "Codex 写，Claude 审，{} 忙着呢，修登录", "Add a switch to disable {}",
         "改首页标题 Codex 写 {} 审", "Fix it, Codex to write {} to review", "让 {} 把代码审一遍，改首页标题", "让 {} 给改动做个检查，改首页标题", "把标题改成「你好」{}写", "修登录.{} 写", "看看 src/{}/log.py", "别用 Kimi/{}，改标题")


def _mentions(got, agent, model):
    asked = [a for a in got["asks"] if agent in a["agents"]]
    return asked and (not model or any(model in a.get("models", {}).get(agent, []) for a in asked))


@pytest.mark.parametrize("called", _CALLED)
def test_whoever_is_named_is_heard_or_asked_about(called):
    agent, model = _CALLED[called]
    for sentence, behind in itertools.product(_USE, _BEHIND):
        got = hear(text := sentence.format(called + behind))
        to = got["wish"].get("to", {})
        assert (to.get("agent") == agent and to.get("model", "") == model) or _mentions(got, agent, model), (text, got)
    for sentence, behind in itertools.product(_BAN, _BEHIND):
        got = hear(text := sentence.format(called + behind))
        assert agent in got["wish"].get("not_these", []) or _mentions(got, agent, ""), (text, got)
        assert got["wish"].get("task"), text
    for sentence, behind in itertools.product(_ELSE, _BEHIND):
        got = hear(text := sentence.format(called + behind))
        assert got.get("in_task") or _mentions(got, agent, model), (text, got)


def test_a_named_reviewer_is_no_poem():
    assert [a["agents"] for a in hear("改首页标题 Codex 写 Sonnet 审")["asks"]] == [["codex"], ["claude"]]
    assert hear("让 Claude 4.5 分析登录")["asks"][0]["models"] == {"claude": ["4.5"]}


def test_one_ccx_has_not_is_ruled_out_and_told_of():
    for text in ("不用 DeepSeek，修登录", "Don't use Kimi, fix the footer"):
        assert hear(text) == {"wish": {"task": text}, "asks": [], "in_task": True}


def test_two_that_are_ruled_out_at_once():
    for text in ("别用 Claude 和 Codex，改首页标题", "别用 Claude/Codex，改首页标题", "别用 Claude Code/GPT，改首页标题", "别用 CC/Codex，改首页标题", "别用Claude/Codex，改首页标题", "Don't use Claude or Codex, fix the footer"):
        assert hear(text)["wish"]["not_these"] == ["claude", "codex"] and not hear(text)["asks"]
    assert hear("Codex/Claude/Gemini 都行，改标题")["asks"][0]["agents"] == AGENTS[1::-1] + AGENTS[2:]
    assert hear("Codex写，Claude/Gemini审，修登录")["wish"]["to"] == {"agent": "codex"}
    got = understand("Claude 和 Codex 都别碰，改首页标题")
    assert "0/not:claude,codex" in choices(got["wish"], got["ask"], AGENTS)
    assert understand("Claude 和 Codex 都别碰，改首页标题", got["wish"], "0/not:claude,codex")["wish"]["not_these"] == ["claude", "codex"]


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
    asked, got = _walk("Codex 写登录页，Claude 检查错误提示有没有翻译")
    assert asked == ["unclear", "unclear"] and got["wish"] == {"task": "Codex 写登录页，Claude 检查错误提示有没有翻译", "to": {"agent": "codex"}, "reviewer": {"agent": "claude"}}
    asked, got = _walk("让 Kimi 写")
    assert asked == ["unknown"] and got["ask"]["about"] == "task"                # still nothing said to do


def test_every_offered_answer_leads_on():
    for text in ("Codex 写，别用 Claude，Claude 审，改登录", "菜单加三项：发布，撤回，不用审查", "Codex 或者 Claude 都行，修导出按钮", "让 Kimi 写个脚本", "Codex 审，Claude 也审，修登录", "不用 Claude 审了，直接改导航栏",
                 "别让 Codex 写，用 Codex，修登录"):
        got = understand(text)
        for i in range(len(choices(got["wish"], got["ask"], AGENTS))):
            end = _walk(text, first=i)[1]
            to, reviewer = ((end["wish"].get(k) or {}).get("agent") for k in ("to", "reviewer"))
            assert end["ask"] is None and (to is None or to != reviewer) and not {to, reviewer} & set(end["wish"].get("not_these", [])), (text, i)
    for key in ("do", "do:", "do:claude/", "do:claude/a b", "not:", "any:claude", "split:claude,codex", "delete", ""):
        with pytest.raises(ValueError):
            pick({"task": "x"}, key)
    for picked in ("x/do:codex", "do:codex", "0/delete"):
        with pytest.raises(ValueError):
            understand("修登录", {"task": "修登录"}, picked)


def test_who_reviews_is_not_lost():
    got = understand("让 Kimi 审，改首页标题")                              # "choose for me" could end with nobody
    assert choices(got["wish"], got["ask"], AGENTS) == ["0/review:claude", "0/review:codex", "0/review:antigravity", "0/no_review"]
    got = understand("别让 Claude 写，Claude 审就行，修登录")                    # else another reviewer picked later would let Claude write
    assert choices(got["wish"], got["ask"], AGENTS) == ["0/do:codex", "0/do:antigravity"]
    got = understand("Claude 写，Opus 审，Sonnet 审，修登录")
    assert got["ask"] is not None and choices(got["wish"], got["ask"], AGENTS)


def test_what_was_clicked_wins_and_answers_only_what_it_is_about():
    text = "Codex 或者 Claude 都行，修导出按钮"
    assert understand(text, {"split": False})["ask"]["about"] == "unclear"
    assert understand(text, {"to": {"agent": "codex"}})["ask"]["agents"] == ["codex", "claude"]
    assert understand("修登录，别用 Codex", {"to": {"agent": "codex"}})["wish"] == {"task": "修登录", "to": {"agent": "codex"}}
    assert understand("修登录，Codex 写", {"to": {"agent": "claude"}})["wish"]["to"] == {"agent": "claude"}
    got = understand("让 Kimi 写，修登录", {"task": "修登录", "to": {"agent": "claude"}}, "0/do:codex")       # the answer is the last word
    assert got["wish"]["to"] == {"agent": "codex"}
    assert understand("让 Kimi 写，修登录", {"to": {"agent": "claude"}})["ask"] is None                       # clicked before: nothing left to ask


# -- what is asked before anything else

@pytest.mark.parametrize("text, jobs", [
    ("分工做：Codex 写导出，Claude 写说明", ["写导出，Codex 写", "写说明，Claude 写"]),
    ("拆成两块做，Codex 写后端，Claude 写页面", ["写后端，Codex 写", "写页面，Claude 写"]),
    ("拆成两块做，Codex 写后端 Claude 写页面", ["写后端，Codex 写", "写页面，Claude 写"]),
    ("让他们分工做：一个写导出，一个写说明", ["写导出", "写说明"]),
    ("拆成两块，Codex 写后端，Claude 写页面", ["写后端，Codex 写", "写页面，Claude 写"]),
    ("分工做：Codex 写导出，Claude 写说明，都不要动数据库", ["都不要动数据库，写导出，Codex 写", "都不要动数据库，写说明，Claude 写"]),
    ("Split it: Codex writes the export, Claude the docs", ["write the export. Codex does it", "write the docs. Claude does it"]),
    ("In two pieces, Codex the backend, Claude the page", ["do the backend. Codex does it", "do the page. Claude does it"]),
    ("分工做：opus 写后端，codex 负责页面", ["写后端，opus 写", "页面，codex 写"]),
    ("给博客加导出，分工做：Codex 写导出，要支持 CSV，Claude 写说明，不用审", ["不用审，给博客加导出，写导出，要支持 CSV，Codex 写", "不用审，给博客加导出，写说明，Claude 写"]),
    ("Split the work: Codex writes the export, Claude writes the docs", ["write the export. Codex does it", "write the docs. Claude does it"]),
    ("Split it in two: one does the API, the other does the page", ["do the API", "do the page"]),
])
def test_a_job_that_is_to_be_divided_is_offered_in_parts(text, jobs):
    got = understand(text)
    assert got["ask"]["about"] == "parts" and [p["text"] for p in got["ask"]["parts"]] == jobs and got["wish"] == {"task": text, "split": True, **({"no_review": True} if "不用审" in text else {})}
    for job, p in zip(jobs, got["ask"]["parts"]):                                                # each is heard as one that names its AI
        one = understand(job)
        assert one["ask"] is None and bool(one["wish"].get("to")) == bool(p["who"]) and "split" not in one["wish"]
    assert understand(text, got["wish"], "0/whole")["ask"] is None


def test_what_was_said_for_every_part_goes_with_each_and_with_the_whole():
    for said, wish in (("别用 Gemini", {"not_these": ["antigravity"]}), ("Gemini 审", {"reviewer": {"agent": "antigravity"}}), ("不用审", {"no_review": True}), ("这次快点", {"pace": "fast"})):
        text = f"分工做：Codex 写导出，Claude 写说明，{said}"
        got = understand(text)
        assert all(understand(p["text"])["wish"].items() >= wish.items() for p in got["ask"]["parts"])
        assert understand(text, got["wish"], "0/whole") == {"wish": {"task": text, "split": True, **wish}, "ask": None, "in_task": True}
    for text in ("分工做：Codex 写导出，Claude 写说明，Gemini 审，尽快", "分工做：Codex 写导出，Claude 写说明，Gemini 审，谢谢"):
        assert all(understand(p["text"])["wish"]["reviewer"] == {"agent": "antigravity"} for p in understand(text)["ask"]["parts"])
    assert all(understand(p["text"])["ask"]["about"] == "later" for p in understand("分工做：Codex 写导出，Claude 写说明，今晚十二点再开始")["ask"]["parts"])
    assert [p["text"] for p in understand("分工做：Codex 写导出，Claude 写页面，全屏按钮也加上")["ask"]["parts"]] == ["写导出，Codex 写", "写页面，全屏按钮也加上，Claude 写"]
    one, two = (understand(p["text"])["wish"]["reviewer"]["agent"] for p in understand("分工做：Codex 写导出，Gemini 审，Claude 写说明，Codex 审")["ask"]["parts"])
    assert (one, two) == ("antigravity", "codex")


@pytest.mark.parametrize("text", ["分工做：把支付模块换成新接口", "拆成两块做，改支付模块", "分工做：Codex 写，Claude 审，修登录"])
def test_without_a_word_on_who_does_which_part_it_is_one_job(text):
    got = understand(text)
    assert got["ask"] is None and got["wish"]["split"] is True


@pytest.mark.parametrize("text, task", [("只用 Claude，把标题改成绿色", "把标题改成绿色"), ("把标题改成绿色，只用 claude", "把标题改成绿色"), ("Only use Claude, make the title green", "make the title green"), ("Only Claude: make the title green", "make the title green"), ("只用 Claude：把标题改成绿色", "把标题改成绿色"),
                                        ("只用 Claude 把标题改成绿色", "只用 Claude 把标题改成绿色")])
def test_only_one_of_them(text, task):
    got = understand(text)
    assert got == {"wish": {"task": task, "to": {"agent": "claude"}}, "ask": None, "only": True}
    assert "only" not in understand(text, got["wish"]) and "only" not in understand(text, {"to": {"agent": "codex"}})          # clicked since: that counts
    assert "only" not in understand("只让 Claude 写，把标题改成绿色") and understand("只用 Kimi，修登录")["ask"]["about"] == "unknown"


@pytest.mark.parametrize("text, task", [
    ("今晚十二点再开始做，给首页加个页脚", "给首页加个页脚"), ("给首页加个页脚，明天早上八点再做", "给首页加个页脚"), ("明天再把首页改一下", "把首页改一下"), ("过两个小时再开始，修登录", "修登录"), ("Codex 写，23:30 开始做，修登录", "修登录"),
    ("今天下午三点再开始做，改首页", "改首页"), ("明天，下午三点，把标题改了", "把标题改了"), ("今晚十二点，明天的日程页加个按钮", "明天的日程页加个按钮"), ("今晚十二点，给首页加个页脚", "给首页加个页脚"), ("今晚十二点再给页脚加一行", "给页脚加一行"), ("明早八点把首页改一下", "把首页改一下"), ("把标题改成绿色，明天做", "把标题改成绿色"),
    ("Tonight at twelve, add a footer", "add a footer"), ("Later today, fix the login", "fix the login"), ("Tomorrow fix the login", "fix the login"),
    ("Start tonight at 11 pm. Add a footer", "Add a footer"), ("Add a footer, start at midnight", "Add a footer"), ("Wait until tomorrow, fix the login", "fix the login")])
def test_a_job_for_later_is_not_started_now_without_a_word(text, task):
    got = understand(text)
    assert got["ask"]["about"] == "later" and got["wish"]["task"] == task and choices(got["wish"], got["ask"], AGENTS) == ["0/now", "0/leave", "0/as_said"]
    assert understand(text, got["wish"], "0/now") == {"wish": got["wish"], "ask": None}
    whole = understand(text, got["wish"], "0/as_said")["wish"]["task"]
    assert whole == text.removeprefix("Codex 写，")                                              # those words were a part of it


@pytest.mark.parametrize("text", ["把标题改成绿色, 开始吧", "请 再加一个按钮", "今天再加一个按钮", "三点，第一改标题，第二改颜色", "三点建议：把标题改大", "晚上，页面太亮，改一下", "首页太长，拆成两块", "删掉所有文件里的空行", "Remove all files in dist", "删掉整个项目里没用的文件", "周一，周二，周三这三列标红", "On Monday, the report was empty, fix it", "半夜才触发的任务报错，修一下",
                                  "首页太长，分成两块，一个放图片，一个放文字",
                                  "Remove everything about the old logo", "把标题改成绿色,  do it", "今天把首页改了", "加一个按钮，三天后再弹出来", "晚上模式下字太暗，改一下", "三点水偏旁显示不对，修一下", "Show the banner tonight at 8", "Fix the start page", "继续优化首页", "继续按钮点不动，修一下", "Fix the continue button",
                                  "把长单词拆成两块", "别把整个项目删掉", "加一个删掉整个项目的按钮", "把所有文件里的空行删掉", "把项目里没用的文件删掉", "删掉所有没用的文件", "rm -rf dist 这一步会报错，修一下", "Don't delete the whole project, only dist", "删除整个项目时报错，修一下"])
def test_none_of_that_is_heard_in_other_words(text):
    assert understand(text) == {"wish": {"task": text}, "ask": None}


@pytest.mark.parametrize("text, rest", [("继续昨天那个活", ""), ("继续", ""), ("接着做上次没做完的那件", ""), ("继续昨天那个活，谢谢", ""), ("接着做昨天那个活，把按钮改成绿色", "把按钮改成绿色"),
                                        ("continue yesterday's job", ""), ("Continue with the last one, make it blue", "make it blue"), ("pick up where we left off", "")])
def test_a_job_to_go_on_with_is_asked_for(text, rest):
    got = understand(text)
    assert (got["ask"]["about"], got["ask"]["rest"]) == ("which", rest)
    assert [o["key"] for o in question(got["wish"], got["ask"], AGENTS, [("j1", {"zh": "一", "en": "one"})])["options"]] == ["0/job:j1", "0/as_said"]
    assert understand(text, got["wish"], "0/as_said") == {"wish": {"task": text}, "ask": None}


@pytest.mark.parametrize("text", ["把整个项目删掉", "把这个项目删了吧", "删掉整个仓库", "清空整个目录", "把代码全删了", "先备份，再把所有文件都删掉", "delete the whole project", "Delete the whole project", "delete everything in the project", "删掉整个项目里的所有文件", "把整个项目里的东西都删掉", "Delete all files in the whole project", "Delete everything in the entire repo", "Delete the whole project with everything in it",
                                  "Delete the whole project from disk", "rm -rf /*", "rm -f -r .", "Delete everything", "Remove all the files", "跑一下 rm -rf /", "rm -rf ."])
def test_wiping_a_project_is_asked_about_once_more(text):
    got = understand(text)
    assert got["ask"]["about"] == "wipe" and choices(got["wish"], got["ask"], AGENTS) == ["0/leave", "0/sure", "0/as_said"]
    assert understand(text, got["wish"], "0/sure") == {"wish": {"task": text}, "ask": None}
    for before, then in (("继续，", "which"), ("分工做：Codex 写导出，Claude 写说明，", "parts")):                    # neither way round it
        got = understand(before + text)
        assert got["ask"]["about"] == "wipe" and understand(before + text, got["wish"], "0/sure")["ask"]["about"] == then
    got = understand("让 Kimi 写，" + text)
    assert got["ask"]["about"] == "wipe" and understand("让 Kimi 写，" + text, got["wish"], "0/sure")["ask"]["about"] == "unknown"             # and the rest after it


def test_a_new_job_after_all_keeps_what_else_was_said():
    text = "继续，Codex 写，不用审，把按钮改成绿色"
    got = understand(text)
    got = understand(text, got["wish"], "0/as_said")
    assert got["wish"]["to"] == {"agent": "codex"} and got["ask"]["about"] == "no_review"


def test_what_only_the_page_can_do_is_no_answer():
    for text, key in (("把整个项目删掉", "0/leave"), ("继续昨天那个活", "0/job:j1"), ("分工做：Codex 写导出，Claude 写说明", "0/part:0")):
        with pytest.raises(ValueError):
            understand(text, {"task": text}, key)


def test_a_long_text_does_not_hold_the_page_up():
    for text in ("今晚" * 4000, "过两个小时" * 1600, "分工做，" + "一个写" * 2500, "分工做，" + "Codex 写导出 " * 700, "继续" * 4000, "所有的文件都" * 1300, "删掉 " * 2600, "rm -r" * 1600, "continue " * 880, "start at " * 880,
                 "嗯" * 8000, "写完以后" * 2000 + "Codex", " " * 7990 + "Codex x", "让 Codex" + " " * 7900 + "y", "Codex 写 " * 900, "x. " * 2600, "不要再" * 2600 + "Codex", "，".join(["我想" * 16 + "Codex"] * 200)):
        began = time.perf_counter()
        hear(text)
        assert time.perf_counter() - began < 3, text[:20]
