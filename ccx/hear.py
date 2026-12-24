"""What a sentence asks for besides the task itself: who does it, who reviews, whom to leave out, split or not, fast or
cheap, "tell me first". Fixed rules, no model call; text in, a `wish` out (the shared interface's word for it).

The rule behind the rules: a name counts as an order only where the words around it say so. A name that belongs to the
task ("the Codex log", "what Codex wrote yesterday") is left alone, and everything in between is `ask`ed back. Nothing is
guessed and nothing that was heard is dropped: `wish` keeps what was clear also when there is something to ask."""
from __future__ import annotations

import re

_EDGE = r"(?<![A-Za-z0-9_./\\-])(?:{})(?![A-Za-z0-9_/\\-]|\.[A-Za-z])"
# what people call them; a model word names its company too
NAMES = {
    "claude": r"claude(?:\s*code)?(?:\s*的?\s*(?P<claude>opus|sonnet|haiku|fable))?|(?P<claude2>opus|sonnet|haiku|fable)|克劳德",
    "codex": r"codex|gpt(?:-?[\d.]+)?(?:-\w+)?",
    "antigravity": r"(?:google\s*)?antigravity|gemini(?:\s*(?P<antigravity>pro|flash))?|反重力",
}
OTHERS = r"kimi|qwen|千问|通义|copilot|grok|deep\s?seek|豆包|智谱|glm(?:-?[\d.]+)?|cursor"
_MENTION = {a: re.compile(_EDGE.format(p), re.I) for a, p in NAMES.items()}
_OTHER = re.compile(_EDGE.format(OTHERS), re.I)


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


_CLAUSE = _rx(r"[，。,;；！!？?\n、]+|\.(?=\s|$)|然后|接着|之后|(?<=[完好])再|\bthen\b|\band\b|\bbut\b")

# -- words around a name. _SMALL is what people say on the way to the point.
_SMALL = (r"(?:嗯+|呃+|啊|那个|那|这个|这件事?|这活|这块|这次|就是|就|你|咱们?|我们?|我想|我要|想|要|麻烦|帮我|帮忙|给我|先|再|也|还是|可以|能不能|可不可以|"
          r"最后|到时候|顺便|直接|干脆|写完|做完|改完|修完|干完|弄完|完了?|好了?|以后|后|了|吧|呗|"
          r"so|um+|uh+|well|ok(?:ay)?|hey|hi|please|pls|just|maybe|also|finally|can|could|would|will|you|i|we|want|need|like|to|let's|then|this time|for this(?: one)?|\s)*")
_HELP = (r"(?:你|来|去|帮我|帮忙|负责|再|先|最后|到时候|后面|顺便|给我|一起|也|就|直接|"
         r"to|can|should|will|must|has to|please|maybe|just|also|then|finally|on this|on it|\s)*")
_LEAD = _rx(r"(?:让|叫|请|交给|派给|由|找|换成?|用|使用|\buse|\blet|\bhave|\bask|\bget|\bgive (?:it|this) to|\bhand (?:it|this) to|\bwant)\s*$")
_USE = _rx(r"(?:用|使用|\buse)\s*$")
_WITH_IT = _rx(rf"^{_SMALL}(?:do|build|make|fix|write|implement|handle)\s+(?:it|this|that)\s+with\s*$")
_LEAD_IN = _rx(rf"^{_SMALL}(?:让|叫|请|交给|派给|由|找|换成?|用|使用|use|let|have|ask|get|give (?:it|this) to|hand (?:it|this) to|want)?\s*$")

_NO_CN = r"(?:不要|不想|不用|不让|不给|不准|不许|不能|不必|别|甭|少)"
_NO_EN = r"(?:do\s*n[o']?t|don’t|does\s*n[o']?t|never|not|without|except(?: for)?|avoid|no|anyone but|anything but)"
_NOT_NEAR = _rx(rf"(?:{_NO_CN}(?:再|又|继续|去|来|总|老|一直)*(?:让|用|叫|给|找|派给|交给|使用|是)?|除了|"
                rf"\b{_NO_EN}\s+(?:(?:want|let|use|have|ask|get|give (?:it|this) to|to|using|letting|again|ever)\s+)*)\s*$")
_NOT_FAR = _rx(rf"(?:不要|不想|不让|别|甭)|\b(?:don'?t|don’t|do not|never|without|avoid)\b")
_NOT_AFTER = _rx(r"^\s*(?:就|先|这次|也)*(?:别|不要|不用|不行|不许|算了|除外|不参与)|^\s*(?:should ?n[o']t|must ?n[o']t|must not|should not|may not|can ?not|out\b|excluded)")

_VERB_CN = (r"(?:写|做|改|修|弄|搞|干|实现|处理|开发|完成|上|重构|翻译?|优化|查|找|跑|测|补|加|删|换|整理|迁移|升级|设计|生成|画|更新|调|接|解决|解释|分析|研究|"
            r"动手|继续|接手|把|给|将|对)")
_VERB_EN = (r"(?:writ(?:e|es)|do(?:es)?|build(?:s)?|fix(?:es)?|implement(?:s)?|code(?:s)?|make(?:s)?|handle(?:s)?|take(?:s)?(?: care of)?|add(?:s)?|"
            r"refactor(?:s)?|translate(?:s)?|update(?:s)?|clean(?:s)?|remove(?:s)?|change(?:s)?|migrate(?:s)?|move(?:s)?|find(?:s)?|explain(?:s)?|finish(?:es)?|run(?:s)?|test(?:s)?|on (?:this|it))\b")
_TOLD = _rx(rf"^{_HELP}(?:{_VERB_CN}|{_VERB_EN})")                                     # after "让 X": what it is to do
# with no "让" in front, only the plain words for doing the work; "Codex 加载慢" and "Codex 改动太大" are about Codex
_DOES = _rx(rf"^{_HELP}(?:(?:写|做|改|修|弄|搞|干|实现|处理|开发|完成)(?![不过了的完好出版动法得成])|{_VERB_EN})")
_PAST = _rx(r"^\s*(?:之前|刚才|昨天|上次|已经|刚|又)?(?:写|做|改|修|弄|搞|干|加|提交?|生成|留|删|实现|处理|开发|完成|审查?|查)(?:过|了|好|完|出来|下来?)*的|"
            r"^\s*(?:之前|刚才|昨天|上次|已经|刚|又)|^\s*(?:wrote|made|did|broke|fixed|added|changed|has(?! to)|had|was|is|were|left|keeps|kept|crashe[sd]|fail(?:s|ed))\b")
_EARLIER = _rx(r"昨天|前天|上次|上周|刚才|刚刚|之前|以前|已经|如果|要是|万一|\b(?:yesterday|last (?:time|week|night)|earlier|previously|already|if|when|whenever)\b")
_BROKEN = _rx(r"会|报错|乱码|失败|出错|有问题|不了|的时候|时候?$|\b(?:fails?|errors?|crash\w*|when|slow(?:ly)?)\b")
_FOR_USERS = _rx(r"用户|客户|支持|允许|能用|可以用|还是用|\b(?:users?|people|customers?|support)\b")
_REVIEW = _rx(rf"^{_HELP}(?:做)?(?:审(?!查功能|批|计)|复审|复核|把关|验收|挑错|挑毛病|检查|过一遍|过一下|过目|reviews?\b|checks?\b|double[- ]?checks?)")
_LOOK = _rx(rf"^{_HELP}(?:帮我)?(?:看|瞧|瞅|盯|瞄|looks?\b|reads?\b|takes? a look)")
_REVIEW_BEFORE = _rx(r"(?:审查|审核|审|复核|把关|检查|review(?:ed|er)?|check(?:ed)?)(?:\s*it)?\s*(?:的?人)?\s*"
                     r"(?:就?用|给|交给|找|让|由|换成?|是|by|with|from|is|to|[:：])\s*$")
# "the Codex log", "Claude 的接口": the name belongs to the task itself
_TOPIC = _rx(r"^\s*(?:的(?!话)|['’]s\b|api\b|sdk\b|cli\b|mcp\b|接口|适配器|插件|模型|日志|文档|命令|设置|配置|额度|账号|对话|会话|记录|登录|支持|集成|"
             r"adapter|plugin|logs?\b|docs?\b|settings?\b|config|sessions?\b|models?\b|quota|parser|output|integration|support\b|accounts?\b)")
_TO = _rx(r"^\s*(?:来|去|帮我|to\b|on (?:this|it)\b\s*[:：,]?)?\s*")
_GIVE = _rx(r"给\s*$")
_INSTEAD = _rx(r"^\s*换成?\s*$")
_FROM = _rx(r"^\s*(?:换成|换掉|换为)")

# -- the orders that name nobody. Each counts only as a clause of its own: "a switch to publish without review" is a task
_SO = r"(?:这次|这个|这件|这活|就|也|都|请|先|,|\s)*"
_END = r"(?:了|吧|就行|就好|呗|哈|please|this time|\s)*"
_SPLIT = _rx(rf"{_SO}(?:你们)?(?:分工|分头|分开|拆开(?:来|同时)?|几家一起)(?:来)?(?:做|干|弄|搞)?{_END}|(?:please\s+)?(?:split|divide) (?:it|this|the work)(?: up)?{_END}")
_WHOLE = _rx(rf"{_SO}(?:不要|别|不用)(?:分工|分头|分开|拆)(?:开|做|分)*{_END}|(?:please\s+)?don['’]?t split(?: it| this)?(?: up)?{_END}|(?:just )?one (?:ai|agent) only")
_FIRST = _rx(r"先说说|先讲讲|先说(?:一下|下)?(?:你的)?(?:打算|想法|思路|计划|方案)|先给我?(?:个|一个)?(?:方案|计划)|先别动手|"
             r"(?:please )?tell me (?:the plan |your plan |what you(?:'ll| will| plan to) do )?first|(?:show|give) me (?:the|a|your) plan first|plan first")
_NO_REVIEW = _rx(rf"{_SO}(?:不用|不要|别|不需要|不必)(?:再|另外|另请|找?别人|别家|找人|请人)*(?:来)?(?:审查?|复审){_END}|{_SO}不审{_END}|"
                 rf"(?:with )?no review(?: needed)?{_END}|skip (?:the )?review{_END}|without (?:a )?review{_END}")
_PACE = {
    "fast": _rx(r"(?:这次|这个|这件)?(?:要|得|尽量|越)?(?:快|快点|快一点|快些|尽快|赶时间|很急|着急)(?:做|弄|搞|完成|越好|的)?(?:吧|就行|就好)?|"
                r"(?:i'?m )?(?:in a )?hurry|asap|as fast as (?:you can|possible)|(?:make it |be |do it )?(?:quick(?:ly)?|fast)|(?:it'?s )?urgent"),
    "cheap": _rx(r"(?:这次|这个|这件)?(?:要|尽量)?省(?:着)?(?:点|一点|些)?(?:用)?\s*(?:token|额度|钱)?(?:吧|就行|就好)?|(?:用)?(?:最)?便宜的?(?:就行|就好)?|"
                 r"(?:keep it |make it |do it )?cheap(?:ly)?|save (?:tokens|quota|money)|use the cheapest(?: one)?"),
    "best": _rx(r"(?:这次)?(?:要|用)?最(?:好|强)的?(?:模型|来|做|就行)*|质量(?:第一|优先)|use the (?:best|strongest)(?: (?:one|model))?|best quality"),
}
_ORDERS = (("split", True, _SPLIT), ("split", False, _WHOLE), ("no_review", True, _NO_REVIEW), *(("pace", k, r) for k, r in _PACE.items()))
_FILLER = _rx(r"^(?:看|查|一下|一眼|一遍|吧|就行|就好|它|这个|好了|了|完|的|呗|有没有问题|代码|the code|it|this|that|please|after(?:wards)?|\s)*$")


def _mentions(text: str) -> list[tuple[int, int, str, str | None]]:
    found = []
    for agent, rule in _MENTION.items():
        for m in rule.finditer(text):
            model = next((v.lower() for v in m.groupdict().values() if v), None)
            found.append((m.start(), m.end(), agent, model))
    found += [(m.start(), m.end(), "", m.group(0)) for m in _OTHER.finditer(text)]
    return sorted(found)


def _clauses(text: str) -> list[tuple[int, int]]:
    """The clauses, an order in front of a colon ("分工做：…", "Split it: …") being one of its own."""
    out, at = [], 0
    for m in _CLAUSE.finditer(text):
        out.append((at, m.start()))
        at = m.end()
    cut = []
    for a, b in [*out, (at, len(text))]:
        colon = re.search(r"[:：]", text[a:b])
        if colon and any(r.fullmatch(text[a:a + colon.start()].strip()) for *_, r in _ORDERS):
            cut += [(a, a + colon.start()), (a + colon.end(), b)]
        else:
            cut.append((a, b))
    return [(a, b) for a, b in cut if text[a:b].strip()]


def _part(before: str, after: str, clause_before: str, opens: bool, writer: bool, last: str) -> str:
    """What one name is there for: do | review | not | topic | unclear. `before` and `after` reach to the next name or the
    end of the clause; `clause_before` is all of the clause in front of the name; `last` is what the name before it was for."""
    if _NOT_NEAR.search(before) or _NOT_AFTER.search(after) or (re.fullmatch(rf"{_SMALL}把\s*", before) and _FROM.search(after)):
        return "not"
    if _TOPIC.match(after) or _PAST.match(after):
        return "topic"
    if _EARLIER.search(clause_before) or _NOT_FAR.search(before) or _FOR_USERS.search(before):
        return "unclear"
    if _REVIEW.match(after) or _REVIEW_BEFORE.search(before):
        return "review"
    if _INSTEAD.match(before) and last not in ("", "not"):              # "把文档里的 Claude 换成 Codex" is an edit
        return "unclear"
    lead, plain = bool(_LEAD.search(before)), bool(_LEAD_IN.match(before))
    if _LOOK.match(after):
        return "unclear" if not (lead or plain or before.rstrip().endswith("给")) else "review" if writer else "do"
    if lead and _TOLD.match(after):
        return "do"
    if lead and not after.strip() and (plain or not _USE.search(before)):               # "用 Codex，…", "…交给 Codex"
        return "do"
    if _WITH_IT.match(before) and not after.strip():
        return "do"
    if plain and _DOES.match(after) and not _BROKEN.search(after):
        return "do"
    if opens and not before.strip() and (not after.strip() or after.lstrip()[:1] in ":："):      # "Codex, add ..."
        return "do"
    return "unclear"


def _only_who(before: str, after: str, last: bool) -> bool:
    """Is nothing left of this stretch once the words that say who and how are gone?"""
    for rule in (_NOT_NEAR, _REVIEW_BEFORE, _LEAD, _GIVE):
        before = rule.sub("", before)
    for rule in (_REVIEW, _LOOK, _DOES):
        if m := rule.match(after):
            after = after[m.end():]
            break
    return bool(re.fullmatch(_SMALL, before, re.I)) and (not last or bool(_FILLER.match(after)))


def hear(text: str) -> dict:
    """{wish, ask}. wish: what was said clearly, only the keys that were: task (the text without the words that only say
    who or how), to and reviewer ({agent, model}), no_review, not_these, split, with (who was named for the parts of a
    split), pace, tell_first.
    ask: None, or what to ask back before anything starts: {about, agents}, where about is
      several   these are all to do the work, and splitting it was not asked for
      unclear   these were named and it is not clear for what
      reviewer  several are to review
      same      the same one is to do it and to review it
      unknown   ccx does not work with these; `part` says for what: do | review
      both      named to do it and to stay out of it
      task      nothing was said about what is to be done"""
    text = (text or "").strip()
    heard: dict[str, list] = {k: [] for k in ("do", "review", "not", "unclear", "topic")}
    unknown, left, in_task, orders = [], [], [], {}
    mentions = _mentions(text)
    last = ""
    for a, b in _clauses(text):
        clause = text[a:b].strip()
        order = next(((k, v) for k, v, r in _ORDERS if r.fullmatch(clause)), None)
        if order:
            orders.setdefault(*order)
            continue
        if _FIRST.match(clause):
            orders["tell_first"] = True
            if _FIRST.fullmatch(clause):
                continue
        here = [m for m in mentions if a <= m[0] < b]
        only_who, bare = bool(here), clause
        for i, (start, end, agent, model) in enumerate(here):
            before = text[here[i - 1][1] if i else a:start]
            after = text[end:here[i + 1][0] if i + 1 < len(here) else b]
            part = last = _part(before, after, text[a:start], i == 0 and a == 0, bool(heard["do"]), last if i else "")
            if part == "do" and _LEAD_IN.match(before):          # "让 Codex 重构支付模块": the task is what comes after
                bare = _TO.sub("", text[end:b]).strip() or clause
            if agent:
                heard[part].append((agent, model))
            elif part in ("do", "review"):
                unknown.append((model, part))
            if part == "topic" or (part == "unclear" and not agent) or not _only_who(before if i == 0 else "", after, i + 1 == len(here)):
                only_who = False
        if not only_who:
            left.append((clause, bare))
            if here and part == "review":
                in_task.append((clause, bare))

    does, reviews, barred, unclear = (list(dict.fromkeys(a for a, _ in heard[k])) for k in ("do", "review", "not", "unclear"))
    unclear = [a for a in unclear if a not in does + reviews + barred]
    model = {a: m for k in ("do", "review") for a, m in heard[k] if m}
    wish = {"task": ("，" if re.search("[\u4e00-\u9fff]", text) else ". ").join(c if len(does) > 1 else bare for c, bare in left), **orders}
    if len(does) == 1:
        wish["to"] = {"agent": does[0], **({"model": model[does[0]]} if does[0] in model else {})}
    elif does and wish.get("split"):
        wish["with"] = [{"agent": a} for a in does]
    if len(reviews) == 1:
        wish["reviewer"] = {"agent": reviews[0], **({"model": model[reviews[0]]} if reviews[0] in model else {})}
        wish.pop("no_review", None)
        if left == in_task and not (does or unclear or unknown):          # "让 Codex 审一下 app.py": reviewing is the job
            wish["to"] = wish.pop("reviewer")
    if barred:
        wish["not_these"] = barred
    if not left:
        del wish["task"]

    def ask(about: str, agents, **more) -> dict:
        return {"wish": wish, "ask": {"about": about, "agents": list(agents), **more}}
    if unknown:
        return ask("unknown", dict.fromkeys(n for n, _ in unknown), part=unknown[0][1])
    if clash := [a for a in does + reviews if a in barred]:
        for k in ("to", "reviewer"):
            if wish.get(k, {}).get("agent") in clash:
                del wish[k]
        return ask("both", dict.fromkeys(clash))
    if len(does) > 1 and not wish.get("split"):
        return ask("several", does)
    if len(reviews) > 1:
        return ask("reviewer", reviews)
    if clash := _same(wish):
        return {"wish": wish, "ask": clash}
    if unclear:
        return ask("unclear", unclear)
    return {"wish": wish, "ask": None} if left else ask("task", [])


def _same(wish: dict) -> dict | None:
    """The same one to do it and to review it: taken out of `wish`, to be asked about."""
    to = (wish.get("to") or {}).get("agent")
    if not to or to != (wish.get("reviewer") or {}).get("agent"):
        return None
    del wish["reviewer"]
    return {"about": "same", "agents": [to]}


def understand(text: str, clicked: dict | None = None) -> dict:
    """{wish, ask} of a sentence and what was clicked beside it, which wins. A clicked wish that holds the task is whole (a
    page sends back the one it was given, changed): the sentence is not heard again."""
    clicked = dict(clicked or {})
    if clicked.get("task"):
        return {"wish": clicked, "ask": _same(clicked)}
    heard = hear(text)
    wish, ask = {**heard["wish"], **clicked}, heard["ask"]
    if "reviewer" in clicked:
        wish.pop("no_review", None)
    elif clicked.get("no_review"):
        wish.pop("reviewer", None)
    if ask:
        doer, reviewer = "to" in clicked or bool(clicked.get("split") and ask["about"] == "several"), bool({"reviewer", "no_review"} & clicked.keys())
        chosen = {(clicked.get(k) or {}).get("agent") for k in ("to", "reviewer")}
        settled = {"several": doer, "both": doer, "reviewer": reviewer, "same": doer or reviewer, "task": False,
                   "unclear": set(ask["agents"]) <= chosen, "unknown": reviewer if ask.get("part") == "review" else doer}
        if ask["about"] == "several" and clicked.get("split") and "to" not in clicked:
            wish["with"] = [{"agent": a} for a in ask["agents"]]
        ask = None if settled[ask["about"]] else ask
    return {"wish": wish, "ask": ask or _same(wish) or (None if wish.get("task") else {"about": "task", "agents": []})}


def choices(wish: dict, ask: dict, agents) -> list[str]:
    """What the person can answer to `ask`, as keys for `pick`. `agents`: the ones ccx can use, best first.
    do:NAME | review:NAME | split:NAME,NAME | as_said (none of it was an order) | any (ccx chooses) | no_review."""
    named, about = ask["agents"], ask["about"]
    others = [a for a in agents if a not in named and a not in wish.get("not_these", [])]
    doer, reviewer = (wish.get("to") or {}).get("agent"), (wish.get("reviewer") or {}).get("agent")

    def do(names):
        return ["do:" + a for a in names if a != reviewer]

    def review(names):
        return ["review:" + a for a in names if a != doer]
    return {"several": lambda: [*do(named), "split:" + ",".join(named), "any"],
            "unclear": lambda: [*([] if doer else do(named)), *([] if reviewer else review(named)), "as_said"],
            "reviewer": lambda: review(named),
            "same": lambda: [*review(others), "no_review"],
            "unknown": lambda: [*(review(others) if ask.get("part") == "review" else do(others)), "any"],
            "both": lambda: [*do(named), "any"]}.get(about, list)()


def pick(wish: dict, key: str) -> dict:
    """The wish with one answer to a question put in. An unknown key is a ValueError."""
    what, _, names = key.partition(":")
    agents = names.split(",") if names else []
    if any(a not in NAMES for a in agents) or bool(agents) != (what in ("do", "review", "split")):
        raise ValueError(key)
    if what == "do":
        left = [a for a in wish.get("not_these", []) if a not in agents]
        return {**{k: v for k, v in wish.items() if k != "not_these"}, "to": {"agent": agents[0]}, **({"not_these": left} if left else {})}
    if what == "review":
        return {**{k: v for k, v in wish.items() if k != "no_review"}, "reviewer": {"agent": agents[0]}}
    if what == "split":
        return {**wish, "split": True, "with": [{"agent": a} for a in agents]}
    if what == "no_review":
        return {**{k: v for k, v in wish.items() if k != "reviewer"}, "no_review": True}
    if what in ("as_said", "any"):
        return dict(wish)
    raise ValueError(key)
