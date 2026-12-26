"""Read-only or write? Inferred from the task text when the caller gives no --mode.

A wrong "write" lets an analysis task edit files; a wrong "read" stops a real change (the sub-agent then says
NEEDS_WRITE and the lead decides). So: an explicit read-only phrase wins, then any edit verb means write, then
analysis verbs mean read; with no clear signal we keep the old default (write) and say so.

"Change the title, don't touch anything else" is no read-only phrase but a limit on a change (#1888). Two things have to
hold for that: what it spares is the rest or a named part, never everything; and a clause of its own orders a change of the
project, not a question, not "how to", not a summary or a plan. In doubt it stays read-only."""
from __future__ import annotations

import re

# "do not modify", "只读" ... — the caller says outright that nothing may change
_READ_ONLY = re.compile(
    r"\bread[- ]only\b|\b(?:do(?:n't| not)|never) (?:modify|change|edit|touch)\b|\bwithout (?:modifying|changing|editing|touching)\b"
    r"|\bno (?:edits|changes)\b|\b(?:do(?:n't| not) make|without making) any (?:edits|changes)\b|只读|只看不改|不要做?任何(?:修改|改动)"
    r"|(?:不要|别|不得|禁止)(?:修改|改动)|不要改|别改|不改动|不修改|(?:不要|别)动(?![手画态词])|不动(?=代码|文件)", re.I)

# Said of a part, these are the usual limits of a brief ("Make total() faster. Never touch the tests"): they decide only when they spare all.
_ONLY_OF_ALL = re.compile(r"never|.*touching|.*mak(?:e|ing)|.*(?:得|禁|动$|任何)", re.I)

# What such a phrase spares. More verbs may come first ("modify or create any files", "修改或删除任何文件").
_VERBS = re.compile(
    r"(?:\s*(?:,|/|\bor\b|\bnor\b|\band\b)+\s*(?:to\s+)?(?:modify|change|edit|touch|create|delete|remove|add|write|rename|move|commit|push|update|fix)(?:ing)?\b)+"
    r"|(?:\s*(?:[、/或和及与]|或者|以及|也?不要|也?别)+\s*(?:修改|改动|删除|删掉|删|新增|增加|添加|新建|创建|移动|提交|写入|改|写|碰|动))+", re.I)
_OBJECT_ENDS = re.compile(
    r"\.(?=\s|$)|\sbut\b(?!\s+(?:the|this|that|these|those|my|our|an?|for|in|what)\b)|,(?!\s*(?:or|nor)\b)|[，。;；:：!！?？\n（）()]"
    r"|\s(?:so|then|while|when|just|only)\s|\sand\s(?!(?:the|any|all|my|our)\b)|的?(?:前提|情况|条件|基础)下|，?(?:而是|只|就)|$", re.I)
_AND = re.compile(r"\s*(?:,|\b(?:or|nor|and)\b)+\s*|\s*(?:[、或和及与]|或者|以及)+\s*", re.I)
# everything: nothing named, "anything", "the code", "any files in the repo", "一行代码"; not "the code in src/", "code style", "文件名"
_WHOLE = r"(?:repo(?:sitory)?|project|code\s?base|folder|directory|work(?:ing\s)?(?:space|\s?tree|\s?copy)|tree|disk)\b"
_ALL = re.compile(
    r"\s*(?:(?:to|in|on)\s+)?(?:(?:the|any|a|an|one|my|our|your|this|that|these|those|all|every|each|of|existing|source|single|whole|entire|actual|project|repo)\s+)*"
    r"(?:" + _WHOLE + r"|(?:code|sources?|files?|lines?|anything|a?thing|nothing|something|everything|stuff|things?|bits?|places?|parts?|contents?)\b"
    r"(?!\s+(?:styles?|names?|formats?|formatting|comments?|paths?|coverage)\b|\.\w|/)"
    r"(?!\s+(?:in|of|under|inside|within|from|outside)\s+(?!(?:(?:the|this|that|my|our|your|whole|entire|it|them)\s*)*(?:" + _WHOLE + r"|here\b|it\b|them\b|$)))"
    r"|(?:it|them|yet|now|here|please|at all|either|this|that|these|those)\b(?!\s+(?!(?:until|before|because|since|for|if|unless|as|in|at|on|yet|now|please|without|even|again|here|either|when|while)\b)\w)|\W*$)"
    r"|\s*(?:任何|所有|全部|整个|我的|这个|这些|那些|这里|现有|一个|一[行处点]|哪怕|半|源|的|到|里|[个行处点])*"
    r"(?:(?:代码|文件|源码)(?!名|夹|风格|格式|注释|路径|[里中]的?(?!任何|所有|全部))|地方|东西|内容|项目|仓库|工程|它们?|[了啊哦吧呢呀啦嘛哈\s]*$)", re.I)
_REST = re.compile(r"\b(?:else|other|others|rest|outside|besides|except|but|remaining)\b|别的|别处|其他|其它|其余|剩下|另外|以外|之外|除了", re.I)

_BEFORE = re.compile(r"(?:别的|别处|其他|其它|其余|剩下)[^,，.。;；:：!！?？\n]{0,12}$")

# edit verbs; the Chinese ones are whole verbs, so "改进建议" / "写法" / "修养" don't count
_WRITE = re.compile(
    r"\b(?:modify|delete|remove|refactor|implement|create|rename|replace|migrate|reformat|bump|rewrite|add)\b"
    r"|改成|改为|改掉|改一下|改好|改名|修改|修复|修好|修正|修一下|重构|实现|新增|添加|增加|加上|加一个|删除|删掉|去掉|"
    r"替换|编写|写入|写一个|写个|写成|改写|创建|新建|迁移|格式化", re.I)    # not 提交: "审查这次提交" is a noun

# English words that are as often nouns ("review the change", "explain this fix"): an edit only when they
# don't follow an article or a determiner
_WEAK = re.compile(r"\b(fix|change|update|edit|write|patch|commit)\b", re.I)
_DET = {"the", "this", "that", "these", "those", "a", "an", "my", "your", "its", "our", "their", "of", "each",
        "every", "last", "latest", "recent", "previous", "next"}

# an order at the start of a clause: "改快一点", "加个按钮", "把标题换了"; counted only beside a limit ("别改别的")
_SENTENCE = re.compile(r"[^.。;；!！?？\n]*(?:\.(?=\w)[^.。;；!！?？\n]*)*[.。;；!！?？\n]?")
_CLAUSE = re.compile(r"([,，:：]|\b(?:and|then)\b|然后|并且|再(?=[改修加删换做]))")
_PLEASE = r"\s*(?:请|帮我|帮忙|给我|麻烦|你|先|只|就|直接|我想|我要|想|要)*"
_ORDER = re.compile(_PLEASE + r"(?:(?:改|修)(?![进养法辞动了]|不[改修])|[加删换](?:一?[个下张条段行]|[了掉上成])|把.{1,40}?(?:[改修删换]|加(?![载密速])))", re.I)
# "make a page", "做个网页": something that is built can only be meant as a change
_BUILD = re.compile(
    r"\s*(?:(?:please|can you|could you|just|help me)\s+)*(?:make|build)\s+(?:me\s+|us\s+)?(?:an?|one)\s+(?:[\w-]+\s+){0,4}?"
    r"(?:page|site|website|app|game|tool|script|button|component|widget|plugin|bot)\b"
    r"|" + _PLEASE + r"(?:做|搭|建|生成)(?:一?[个款]|[出成])[^,，]{0,20}?(?:网页|页面|网站|游戏|应用|小程序|程序|工具|脚本|按钮|插件|组件)", re.I)
# what is asked for is a text for the person, and what is only talked about
_TELLS = re.compile(
    r"\b(?:summar(?:y|ies)|plans?|reports?|recommendations?|suggestions?|proposals?|analysis|overview|explanation|description|review|notes?|list|table|diagram|design|answer|"
    r"decision|comparison|estimate|options?)\b|总结|方案|报告|计划|建议|清单|表格|说明|介绍|分析|对比|评审|意见|思路|笔记|大纲|流程图|讲清|讲一[下讲]|结论", re.I)
_ASKED = re.compile(r"^\s*(?:should|shall|(?:can|could|may|might|would|will|do|does|did) (?!you\b)|is|are|was|were|has|have)\b"
                    r"|\bwhether\b|要不要|该不该|是否|会不会|是不是|有没有|能不能(?!帮)|可不可以(?!帮)|吗|什么|哪[里些个儿]?|多少|多久|[大多好]不[大多好]|值不值", re.I)
_REQUEST = re.compile(r"\b(?:can|could|would|will) you\b|\bplease\b|帮我|帮忙|麻烦|请", re.I)
_HOW = re.compile(r"\b(?:how|(?:where|what|when|whether) to)\b|怎么|如何|怎样", re.I)

_READ = re.compile(
    r"\b(?:analy[sz]e|analysis|review|explain|find|search|look (?:at|up|into)|compare|inspect|read|summari[sz]e|"
    r"assess|evaluate|investigate|diagnose|list|report|audit|check|why|what|which|where|how does)\b"
    r"|分析|审查|审阅|评审|解释|说明一下|查找|找出|找到|对比|比较|检查|阅读|看一下|看看|总结|评估|调查|诊断|列出|报告|"
    r"建议|为什么|是什么|怎么回事|哪里|哪些", re.I)


def _weak_edit(t: str):
    for m in _WEAK.finditer(t):
        before = re.findall(r"[A-Za-z']+", t[:m.start()])
        if not before or before[-1].lower() not in _DET:
            return m
    return None


def _built(t: str):
    """The clause that begins with something to build; not "做个网页要多久", nor "做个网页的方案"."""
    return next((m for c in _CLAUSE.split(t) if (m := _BUILD.match(c)) and not _ASKED.search(c) and not _TELLS.search(c, m.end())), None)


def _orders(t: str) -> bool:
    """Is a change of the project ordered, and not only asked or talked about ("explain how to add a button")?"""
    for s in _SENTENCE.findall(t):
        if s.rstrip()[-1:] in ("?", "？") and not _REQUEST.search(s):
            continue
        how = ""                                           # "how to find and fix": the second verb is as far from an order as the first
        for c in _CLAUSE.split(s):
            if _CLAUSE.fullmatch(c):
                how = how if c.lower() == "and" or c == "并且" else ""
                continue
            m = next((m for m in _WRITE.finditer(c) if not re.match(r"[的后过前]", c[m.end():])), None) or _weak_edit(c) or _ORDER.match(c) or _BUILD.match(c)
            looks = _READ.search(c) or _HOW.search(c)
            how = how or (_HOW.search(c) or [""])[0]
            if m and not how and not (looks and looks.start() < m.start()) and not _ASKED.search(c) and not _TELLS.search(c, m.start()):
                return True
    return False


def _spares(t: str, m) -> tuple[str, int]:
    """What the phrase m leaves alone ("all", "rest" or "part"), and where that ends."""
    start = v.end() if (v := _VERBS.match(t, m.end())) else m.end()
    end = _OBJECT_ENDS.search(t, start).start()
    named = _AND.split(t[start:end])
    kinds = {"rest" if _REST.search(x) else "all" if _ALL.match(x) else "part" for x in named}
    if kinds == {"all"} and not "".join(named).strip():    # "其他的不要改": it stands before
        kinds = {"rest" if _BEFORE.search(t[:m.start()]) else "all"}
    return next(k for k in ("all", "part", "rest") if k in kinds), end


def _limits(t: str) -> tuple[str, str]:
    """-> ("read" or "write" when a phrase about what may change decides it, else "", that phrase)."""
    left, at, part, last = "", 0, False, ""
    for m in _READ_ONLY.finditer(t):
        if m.start() < at:
            continue
        spared, end = _spares(t, m)
        if re.match(r"read|只", m.group(0), re.I) or spared == "all":
            return "read", m.group(0)
        if _ONLY_OF_ALL.match(m.group(0)):
            continue
        left, at, part, last = left + t[at:m.start()] + " ", end, part or spared == "part", last or m.group(0)
    if not last:
        return "", ""
    left += t[at:]
    if _orders(left):
        return "write", last
    # "the title in blue, nothing else": no verb it knows, but nothing that speaks against a change either
    doubt = part or any(x.search(left) for x in (_WRITE, _READ, _TELLS, _HOW, _ASKED)) or not re.search(r"\w", _REST.sub("", left))
    return "read" if doubt else "", last


def infer_mode(text: str) -> tuple[str, str]:
    """-> (mode, why). mode is "read" or "write"; why names the words that decided it (or that none did)."""
    t = text or ""
    mode, words = _limits(t)
    if mode:
        return mode, f"says read-only ({words!r})" if mode == "read" else f"asks for a change, with a limit ({words!r})"
    m = None if words else _WRITE.search(t) or _weak_edit(t) or _built(t)
    if m:
        return "write", f"asks for a change ({m.group(0)!r})"
    m = _READ.search(t)
    if m:
        return "read", f"analysis only ({m.group(0)!r}), no edit verb"
    return "write", "no clear read or edit verb: kept the default (write)"


def resolve_mode(explicit: str | None, text: str) -> dict:
    """{mode, source: explicit|inferred|default, why}. An explicit --mode always wins."""
    if explicit:
        return {"mode": explicit, "source": "explicit", "why": "--mode given"}
    mode, why = infer_mode(text)
    return {"mode": mode, "source": "default" if why.startswith("no clear") else "inferred", "why": why}
