"""Read-only or write? Inferred from the task text when the caller gives no --mode.

A wrong "write" lets an analysis task edit files; a wrong "read" stops a real change (the sub-agent then says
NEEDS_WRITE and the lead decides). So: an explicit read-only phrase wins, then any edit verb means write, then
analysis verbs mean read; with no clear signal we keep the old default (write) and say so.

"Change the title, don't touch anything else" is no read-only phrase but a limit on a change (#1888): it is one when
it spares the rest, or a named part, and the text asks for an edit besides."""
from __future__ import annotations

import re

# "do not modify", "只读" ... — the caller says outright that nothing may change
_READ_ONLY = re.compile(
    r"\bread[- ]only\b|\bdo(?:n't| not) (?:modify|change|edit|touch)\b|\bwithout (?:modifying|changing|editing)\b"
    r"|\bno (?:edits|changes)\b|只读|不要改|不要修改|别改|不改动|不修改|不动(?:代码|文件)", re.I)

# what such a phrase spares: everything ("anything", "the code", or nothing named) means read-only; the rest means that
# something else is to change; whatever else is named is a part ("the tests")
_ALL = re.compile(
    r"\s*(?:to\s+|in\s+)?(?:(?:the|any|my|our|this|that|these|those|all|of|existing|source|single)\s+)*(?:(?:code(?:base)?|sources?|"
    r"files?|anything|something|everything|it|this|that|them|these|those|repo(?:sitory)?|project|stuff|things?)\b"
    r"(?!\s+(?:in|of|under|inside|from|to|that|which)\b|\.\w|/)|(?:yet|now|here|please|at all)\b|$)"
    r"|\s*(?:任何|所有|全部|我的|这个|这些|现有|源|的|到)*(?:代码|文件|源码|东西|内容|项目|仓库|它们?|[了动啊哦吧呢呀]|$)", re.I)
_REST = re.compile(r"\b(?:else|other|others|rest|outside|besides|except|but|remaining)\b|别的|别处|其他|其它|其余|剩下|另外|以外|之外|除了", re.I)
_OBJECT_ENDS = re.compile(r"\.(?=\s|$)|\sbut\s+(?!(?:the|this|that|these|those|my|our|an?|for|in|what)\b)|[,，。;；:：!！?？\n、（）()]|\s(?:and|so|then|while|when|just|only)\s|的?(?:前提|情况|条件|基础)下|，?(?:而是|只|就)|$", re.I)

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

# an order at the start of a clause, where the word alone is clear: "改快一点", "加个按钮", "做个网页", "make a page"
_CLAUSE = re.compile(r"[,，.。;；:：!！?？\n]|\b(?:and|then)\b|然后|并且|再(?=[改修加删换做])")
_ORDER = re.compile(
    r"\s*(?:(?:please|can you|could you|just|help me)\s+)*(?:make|build)\s+(?:me\s+|us\s+)?(?:an?|some|one)\s"
    r"|\s*(?:请|帮我|帮忙|给我|麻烦|你|先|只|就|直接|我想|我要|想|要)*"
    r"(?:(?:改|修)(?![进养法辞]|不[改修])|[加删换](?:一?[个下张条段行]|[了掉上成])|把.+?[改修加删换]|(?:做|搭|建|生成)(?:一?个|一[份张款]|[出成]))", re.I)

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


def _order(t: str):
    """The clause that begins with an order to change or make something; not "做个对比", which is to look."""
    return next((m for c in _CLAUSE.split(t) if (m := _ORDER.match(c)) and not _READ.search(c)), None)


def _asks_in_a_clause(t: str) -> bool:
    """Is an edit asked for, and not only talked about ("explain how to add a button")?"""
    for c in _CLAUSE.split(t):
        m, looks = _WRITE.search(c) or _weak_edit(c) or _order(c), _READ.search(c) or re.search(r"\bhow\b|怎么|如何", c, re.I)
        if m and not (looks and looks.start() < m.start()):
            return True
    return False


def _limits(t: str) -> tuple[str, str]:
    """-> (the text without the phrases that only spare something, the phrase that says read-only or "")."""
    left, at, part, last = "", 0, False, ""
    for m in _READ_ONLY.finditer(t):
        if m.start() < at:
            continue
        end = m.end() + _OBJECT_ENDS.search(t, m.end()).start() - m.end()
        spared = t[m.end():end]
        rest = _REST.search(spared)
        if re.match(r"read|只读", m.group(0), re.I) or not rest and _ALL.match(spared):
            return t, m.group(0)
        left, at, part, last = left + t[at:m.start()] + " ", end, part or not rest, last or m.group(0)
    left += t[at:]
    if last and not _asks_in_a_clause(left) and (part or _READ.search(left) or not re.search(r"\w", left)):
        return t, last
    return left, ""


def infer_mode(text: str) -> tuple[str, str]:
    """-> (mode, why). mode is "read" or "write"; why names the words that decided it (or that none did)."""
    t, only = _limits(text or "")
    if only:
        return "read", f"says read-only ({only!r})"
    m = _WRITE.search(t) or _weak_edit(t) or _order(t)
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
