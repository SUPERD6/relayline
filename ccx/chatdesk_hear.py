"""What a sentence typed into the chat page asks for besides the task: who does it, who reviews, split or not, fast or
cheap, "tell me first". Fixed rules, no model call (docs/chat-page.md). Nothing here picks an AI: what is not said stays
None and ccx decides as always. When a name is there but its part in the work is not clear, `ask` says so and the page
asks; it never guesses."""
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

_CLAUSE = re.compile(r"[，。,;；！!？?\n]+|\.(?=\s|$)|然后|接着|之后|(?<=[完好])再|\bthen\b|\band\b|\bbut\b", re.I)
_HELP = r"(?:来|去|帮我|帮忙|负责|再|先|最后|给我|一起|to|can|should|will|must|please|\s)*"
_DO = re.compile(rf"^{_HELP}(?:写|做|改|修|弄|搞|干|实现|处理|开发|完成|上|build|writes?\b|does?\b|fix|implement|code\b|make|handle|take)", re.I)
_REVIEW = re.compile(rf"^{_HELP}(?:做)?(?:审|复审|复核|把关|验收|挑错|挑毛病|检查|过一遍|reviews?\b|checks?\b|double-?check)", re.I)
_LOOK = re.compile(rf"^{_HELP}(?:看|瞧|look|read)", re.I)
_REVIEW_BEFORE = re.compile(r"(?:审查|审核|审|复核|把关|检查|review(?:ed|er)?|check(?:ed)?)(?:\s*it)?\s*(?:的?人)?\s*"
                            r"(?:就?用|给|交给|找|让|由|换成?|是|by|with|from|is|to|[:：])?\s*$", re.I)
_LEAD = re.compile(r"(?:让|叫|用|请|交给|派给|由|找|换成?|使用|\buse|\bwith|\blet|\bhave|\bask|\bget|\bgive (?:it|this) to|\bby)\s*$", re.I)
_NOT = re.compile(r"(?:不要|不用|不让|不想用|不给|别|别再|除了|don'?t\s*(?:use|let|give (?:it|this) to)?|not|without|except|no)\s*"
                  r"(?:让|用|叫|给|找|派给|交给)?\s*$", re.I)
# "the Codex log", "Claude 的接口": the name belongs to the task itself
_TOPIC = re.compile(r"^\s*(?:的|'s\b|api\b|sdk\b|cli\b|mcp\b|接口|适配器|插件|模型|日志|文档|命令|设置|配置|额度|账号|对话|会话|记录|"
                    r"adapter|plugin|logs?\b|docs?\b|settings?\b|config|sessions?\b|models?\b|quota|parser|output|integration)", re.I)

_SPLIT = re.compile(r"分工做|分头做|分开做|拆开(?:来|同时)?做|几家一起|split (?:it|this|the work)|divide (?:it|this|the work)", re.I)
_WHOLE = re.compile(r"(?:不要|别|不用)(?:分工|分头|分开|拆)|don'?t split|one (?:ai|agent) only", re.I)
_FIRST = re.compile(r"先说说|先讲讲|先说(?:一下|下)?(?:你的)?(?:打算|想法|思路|计划|方案)|先给我?(?:个|一个)?(?:方案|计划)|先别动手|"
                    r"tell me (?:the plan |your plan )?first|(?:show|give) me (?:the|a|your) plan first|plan first", re.I)
_NO_REVIEW = re.compile(r"(?:不用|不要|别|不需要|不必)(?:再|另外|另请|找?别人|别家)*(?:来)?审|不审|no review|skip (?:the )?review|without (?:a )?review", re.I)
# a pace counts only as a clause of its own: "让首页快一点" is a task
_PACE = {
    "fast": re.compile(r"(?:这次|这个|这件)?(?:要|得|尽量|越)?(?:快|快点|快一点|快些|尽快|赶时间|很急|着急)(?:做|弄|搞|完成|越好|的)?(?:吧|就行|就好)?|"
                       r"(?:i'?m )?(?:in a )?hurry|asap|as fast as (?:you can|possible)|(?:make it |be |do it )?(?:quick(?:ly)?|fast)|(?:it'?s )?urgent", re.I),
    "cheap": re.compile(r"(?:这次|这个|这件)?(?:要|尽量)?省(?:着)?(?:点|一点|些)?(?:用)?\s*(?:token|额度|钱)?(?:吧|就行|就好)?|(?:用)?(?:最)?便宜的?(?:就行|就好)?|"
                        r"(?:keep it |make it |do it )?cheap(?:ly)?|save (?:tokens|quota|money)|use the cheapest(?: one)?", re.I),
    "best": re.compile(r"(?:这次)?(?:要|用)?最(?:好|强)的?(?:模型|来|做|就行)*|质量(?:第一|优先)|use the (?:best|strongest)(?: (?:one|model))?|best quality", re.I),
}
_FILLER = re.compile(r"^(?:一下|吧|就行|就好|它|这个|好了|了|完|的|it|this|that|please|the code|代码|\s)*$", re.I)


def _mentions(text: str) -> list[tuple[int, int, str, str | None]]:
    found = []
    for agent, rule in _MENTION.items():
        for m in rule.finditer(text):
            model = next((v.lower() for v in m.groupdict().values() if v), None)
            found.append((m.start(), m.end(), agent, model))
    found += [(m.start(), m.end(), "", m.group(0)) for m in _OTHER.finditer(text)]
    return sorted(found)


def _clauses(text: str) -> list[tuple[int, int]]:
    out, at = [], 0
    for m in _CLAUSE.finditer(text):
        out.append((at, m.start()))
        at = m.end()
    return [(a, b) for a, b in [*out, (at, len(text))] if text[a:b].strip()]


def _part(before: str, after: str, first: bool, writer: bool) -> str:
    """What one name is there for: do | review | not | topic | unclear."""
    if _NOT.search(before):
        return "not"
    if _REVIEW.match(after) or _REVIEW_BEFORE.search(before):
        return "review"
    if _TOPIC.match(after):
        return "topic"
    if _LOOK.match(after):
        return "review" if writer else "do"
    if _DO.match(after) or _LEAD.search(before):
        return "do"
    if first and not before.strip() and (not after.strip() or after.lstrip()[:1] in ":："):       # "Codex, add ..."
        return "do"
    return "unclear"


def hear(text: str) -> dict:
    """{to, model, reviewer, not, split, pace, tell_first, task, ask}. task: the text without the clauses that only say
    who or how, for a title. reviewer "none": no separate review wanted.
    ask: None, or {about: who | reviewer | same | unknown | task, agents: [...]}: the page must ask before anything starts."""
    text = (text or "").strip()
    does, reviews, barred, unclear, unknown = [], [], [], [], []
    mentions, left = _mentions(text), []
    for a, b in _clauses(text):
        here = [m for m in mentions if a <= m[0] < b]
        only_words = bool(here)
        for i, (start, end, agent, model) in enumerate(here):
            before = text[here[i - 1][1] if i else a:start]
            after = text[end:here[i + 1][0] if i + 1 < len(here) else b]
            part = _part(before, after, i == 0 and a == 0, bool(does))
            if part == "topic" or (part == "unclear" and not agent):
                only_words = False
            elif not agent:
                unknown.append(model)
            else:
                {"do": does, "review": reviews, "not": barred, "unclear": unclear}[part].append((agent, model))
            lead_in = before
            for rule in (_NOT, _REVIEW_BEFORE, _LEAD):
                lead_in = rule.sub("", lead_in)
            if not _FILLER.match(lead_in) and i == 0:           # "支付这块让 Codex 干": the task is in front of the name
                only_words = False
            rest = after
            for rule in (_REVIEW, _DO, _LOOK):
                if m := rule.match(rest):
                    rest = rest[m.end():]
                    break
            if i + 1 == len(here):
                rest = _FILLER.sub("", rest)
                if rest.strip():
                    only_words = False
        clause = text[a:b].strip()
        said = only_words or any(r.fullmatch(clause) for r in (*_PACE.values(), _SPLIT, _WHOLE, _FIRST, _NO_REVIEW))
        if not said:
            left.append(clause)
    pace = next((k for k, r in _PACE.items() if any(r.fullmatch(text[a:b].strip()) for a, b in _clauses(text))), None)
    out = {"to": None, "model": None, "reviewer": "none" if _NO_REVIEW.search(text) else None,
           "not": sorted({a for a, _ in barred}), "split": False if _WHOLE.search(text) else True if _SPLIT.search(text) else None,
           "pace": pace, "tell_first": bool(_FIRST.search(text)),
           "task": ("，" if re.search("[\u4e00-\u9fff]", text) else ". ").join(left), "ask": None}

    def ask(about: str, agents) -> dict:
        return {**out, "ask": {"about": about, "agents": sorted(set(agents))}}

    if unknown:
        return ask("unknown", unknown)
    if len({a for a, _ in does}) > 1 and not out["split"]:
        return ask("who", [a for a, _ in does])
    if len({a for a, _ in reviews}) > 1:
        return ask("reviewer", [a for a, _ in reviews])
    if does and len({a for a, _ in does}) == 1:
        out["to"], out["model"] = does[0][0], next((m for _, m in does if m), None)
    if reviews:
        out["reviewer"] = reviews[0][0]
    if out["to"] and out["to"] == out["reviewer"]:
        return ask("same", [out["to"]])
    if unclear and not (does or reviews):
        return ask("who", [a for a, _ in unclear])
    return out if left else ask("task", [])
