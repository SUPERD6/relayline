"""Read-only or write? Inferred from the task text when the caller gives no --mode.

A wrong "write" lets an analysis task edit files; a wrong "read" stops a real change (the sub-agent then says
NEEDS_WRITE and the lead decides). So: an explicit read-only phrase wins, then any edit verb means write, then
analysis verbs mean read; with no clear signal we keep the old default (write) and say so.

"Change the title, don't touch anything else" is no read-only phrase but a limit on a change (#1888). Two things have to
hold for that: what it spares is the rest or a named part, never everything; and a clause begins with the order to change
something ("fix …", "把 …"), not a question, not "how to", not a summary or a plan. And where the text asks to look, tell or
run besides (not as the last step), only "find it and fix it" is such an order. What follows "PR 12:" or 「这个改动：」 is a
title and orders nothing but "fix it". In doubt it stays read-only."""
from __future__ import annotations

import re

# "do not modify", "只读" ... — the caller says outright that nothing may change
_READ_ONLY = re.compile(
    r"\bread[- ]only\b|\b(?:do(?:n't| not)|never) (?:modify|change|edit|touch)\b|\bwithout (?:modifying|changing|editing|touching)\b"
    r"|\bchange nothing(?=\s*(?:[.,;:!?]|\band\b|$))"
    r"|\bno (?:edits|changes)\b|\b(?:do(?:n't| not) make|without making) any (?:edits|changes)\b|只读|只看不改|不要做?任何(?:修改|改动)"
    r"|(?:不要|别|不得|禁止)(?:修改|改动)|不要改|别改|不改动|不修改|(?:不要|别)动(?![手画态词])|不动(?=代码|文件)", re.I)

# Said of a part, these are the usual limits of a brief ("Make total() faster. Never touch the tests"): they decide only when they spare all.
_ONLY_OF_ALL = re.compile(r"never|.*touching|.*mak(?:e|ing)|.*(?:得|禁|(?<!改)动$|任何)", re.I)

# More verbs can precede the object ("modify or create any files"). A word
# boundary alone would also swallow a filename like "update.py" as a verb.
_VERBS = re.compile(
    r"(?:\s*(?:,|/|\bor\b|\bnor\b|\band\b)+\s*(?:to\s+)?(?:modify|change|edit|touch|create|delete|remove|add|write|rename|move|commit|push|update|fix)(?:ing)?(?=[,\s]|$))+"
    r"|(?:\s*(?:[、/或和及与]|或者|以及|也?不要|也?别)+\s*(?:修改|改动|删除|删掉|删|新增|增加|添加|新建|创建|移动|提交|写入|改|写|碰|动))+", re.I)
# Only an explicit example or explanation continues the list. A short filename
# at the end of a sentence ("a.c.") must leave the next instruction intact.
_INLINE_STOP = re.compile(r"(?<![\w./\\-])(e\.g|i\.e|incl)\.,?(?=[ \t]+\S)", re.I)
_OBJECT_ENDS = re.compile(
    r"\.(?=\s|$)|\sbut\b(?!\s+(?:the|this|that|these|those|my|our|an?|for|in|what)\b)|,(?!\s*(?:or|nor)\b)|[，。;；:：!！?？\n（）()]"
    r"|\s(?:so|then|while|when|just|only)\s|\sand\s(?!(?:the|any|all|my|our)\b)|的?(?:前提|情况|条件|基础)下|，?(?:而是|只|就)|$", re.I)
_AND = re.compile(r"\s*(?:,|\b(?:or|nor|and)\b)+\s*|\s*(?:[、或和及与]|或者|以及)+\s*", re.I)
_CHECK_STEP = re.compile(r"(?:and|then|finally|afterwards)\s+(?:run|check|test|have)\s+", re.I)
# everything: nothing named, "anything", "the code", "any files in the repo", "一行代码"; not "the code in src/", "code style", "文件名"
_WHOLE = r"(?:repo(?:sitory)?|project|code\s?base|folder|directory|work(?:ing\s)?(?:space|\s?tree|\s?copy)|tree|disk)\b"
_SOURCE_NOUN = r"(?:代码|文件|源码)"
# Keep the global ban for ambiguous continuations. Only clear feature names
# count as labels, and they still take part in the target overlap check.
_COMPOUND_NAME = re.compile(r"(?:文件(?:上传|下载|预览)|代码生成)(?:功能)?")
_ALL = re.compile(
    r"\s*(?:(?:to|in|on)\s+)?(?:(?:the|any|a|an|one|my|our|your|this|that|these|those|all|every|each|of|existing|original|current|local|tracked|production|source|single|whole|entire|actual|project|repo)\s+)*"
    r"(?:" + _WHOLE + r"|(?:code|sources?|files?|lines?|anything|a?thing|nothing|something|everything|stuff|things?|bits?|places?|parts?|contents?)\b"
    r"(?!\s+(?:styles?|names?|formats?|formatting|comments?|paths?|coverage)\b|\.\w|/)"
    r"(?!\s+(?:in|of|under|inside|within|from|outside)\s+(?!(?:(?:the|this|that|my|our|your|whole|entire|it|them)\s*)*(?:" + _WHOLE + r"|code\b(?!\s+\w|/|\.\w)|here\b|it\b|them\b|$)))"
    r"|(?:it|them|yet|now|here|please|at all|either|this|that|these|those)\b(?!\s+(?!(?:until|before|because|since|for|if|unless|as|in|at|on|yet|now|please|without|even|again|here|either|when|while|directly|yourself|anyway|right|just)\b)\w)|\W*$)"
    r"|\s*(?:任何|所有|全部|整个|我的|这个|这些|那些|这里|现有|原来|原有|当前|本地|一个|一[行处点]|哪怕|原|半|源|的|到|里|[个行处点])*"
    r"(?:" + _SOURCE_NOUN + r"(?!名|夹|风格|格式|注释|路径|[里中]的?(?!任何|所有|全部))|地方|东西|内容|项目|仓库|工程|它们?|[了啊哦吧呢呀啦嘛哈\s]*$)", re.I)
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

# An order stands at the start of a clause; anywhere else a verb is only talked about ("a plan to refactor", "when I delete a
# user") or forbidden ("don't commit"). Counted only beside a limit ("别改别的").
_SENTENCE = re.compile(r"[^.。;；!！?？\n]*(?:\.(?=[\w/\\])[^.。;；!！?？\n]*)*[.。;；!！?？\n]?")
_CLAUSE = re.compile(r"([,，:：]|\b(?:and|then)\b|然后|并且)")
_POLITE = r"\s*(?:[-*\d]+\s+)?(?:(?:please|can you|could you|would you|just|only|now|also|but|so|first|help me(?: to)?|go ahead and|i(?: want| need|'d like) you to|let's)\s+)*"
_PLEASE = r"\s*(?:的?(?:前提|情况|条件|基础)下)?(?:请|帮我|帮忙|给我|麻烦|你|但是?|先|只|就|再|直接|我想|我要|想|要|需要)*"
# Keep the order and its file target in sync when a Chinese verb abuts the path.
# The 把…并… construction can use either deletion verb without broadening
# the set of verbs that can introduce a standalone filename.
_EDIT_VERB = r"(?:修改(?!历史|记录|内容)|修复|改动一下|重构|实现|新增|添加|增加|去掉|替换|编写|写入|创建|新建|迁移|格式化)"
_FILE_VERB = rf"(?:{_EDIT_VERB}|删除)"
# English orders need a separate object. See _order_start for bare file names.
_ORDER = re.compile(
    _POLITE + r"(?:(?:modify|delete|remove|refactor|implement|create|rename|replace|migrate|reformat|bump|rewrite|add|fix|change|update|edit|patch|make)"
    r"(?!\s+(?:is|was|works|landed|sure|certain|sense|notes|an? (?:guess|note)|on|up|log|me|us)\b)"
    r"|write(?!\s+(?:it|this|that|them|up|down|me|us)\b))(?=[ \t]+\S)"
    r"|" + _PLEASE + r"(?:" + _FILE_VERB + r"|(?:改|修)(?![进养法辞动了天日改]|.了|不[改修])|写[一个成]|[加删换](?:一?[个下张条段行]|[了掉上成])"
    r"|把.{1,40}?(?:(?<![修更])改(?!动(?!一下))|[修更]改(?=[一下成为掉好得到]|$)|修(?!改)|[删换]|加(?![载密速]))(?![^,，]*的\s*[^\s,，]{2})|(?![^,，]*把|[^,，]{0,10}(?:如果|假如|要是|万一|假设|觉得|认为|以为|担心|怕|嫌|听|说|想|为啥|咋|谁|当初|考虑|打算|准备|计划))[^\s,，]{1,10}?(?:[改换][成为](?![^,，]*的\s*[^\s,，]{2})|改[大小快慢长短]))"
    r"(?!了|(?![成为])[^,，]{0,2}[的过])", re.I)
_WHEN = re.compile(r"(?<![同小及临定实延])时(?![间区长刻钟效])|时候|[以之]后|后$", re.I)
# "the delete button is broken", "删除功能坏了": what goes wrong, not what to do, unless it is to be fixed
_WRONG = re.compile(r"\b(?:is|are|was|were|fails?|failed|breaks?|broken|crash\w*|does(?:n't| not)|throws?|hangs?)\b|坏|报错|错误|出错|失败|问题|不了|不对|不上|不动|崩|卡住|没反应|没用|没刷新|无法|无效|空白|异常|\bdo(?:es)? nothing\b|\bno longer\b|\bcan(?:'t|not)\b", re.I)
_REPAIR = re.compile(r"\b(?:fix|patch)$|[修把]|改[成为]", re.I)
# The text asks to look, to tell or to run something: then "refactored the login, please review" and "PR 12: fix the login" are only what is
# looked at. "Find the bug and fix it" still orders a change.
_LOOKS = re.compile(
    _POLITE + r"(?:(?:\w+ly|double)[\s-]+)?(?:review|explain|translate|find|look|compare|inspect|read|summari[sz]e|assess|evaluate|investigate|diagnose|list|report|audit|check|analy[sz]e|tell|show|give|let me|"
    r"propose|suggest|describe|run|test|build|try|see|debug|reproduce)\b"
    r"|" + _PLEASE + r"(?:查|看|瞧|读|翻译|审|检查|分析|解释|说|讲|告诉|评|对比|比较|总结|列|想|调查|诊断|跑|运行|测|试|找|给我|出个|出一)", re.I)
# wherever it stands: "do a code review of PR 12: fix the login", "把这次的改动检查一下"; not "review" as the last step of a change
_WONDERS = re.compile(r"\breview|\blook(?:ing)?\s+(?:at|into|over|through)\b|\b(?:a|quick|close|good) look\b|\baudit|\bexplain|\bwalk (?:me|us)\b|\bgo (?:through|over)\b|\bverify\b|\binvestigat|\bdiagnos|\banaly[sz]|"
                      r"\bunderstand|出来|列[一下成个]|整理|归类|汇总|统计|聊聊|聊一|商量|讨论|先别|数一|告诉我|[讲说念发找列读]给|\bdescribe\b|\bcompare\b|\bsummar|看看|看一|过一[遍下]|看下|看眼|我看|审查|审阅|审一|审下|评审|评估|估一|估算|分析|解释|查一|查下|查查|检查|讲讲|讲一|说说|介绍|描述|梳理|了解|理解|确认|验证|对比|调查|诊断|"
                      r"\bwhy\b|\b(?:tell|show|give) me\b|\blet me know\b|\bfind out\b|\breproduc|\bdo you think\b|\bhow to\b|为什么|怎么|如何|原因|复现|怎样", re.I)
# a check as the last step of a change: "…, then run the tests", 「…，最后检查一下」
_LAST = re.compile(r"(?:最后(?!一?[个次份处])|(?:做|改|写|修)(?:完|好)(?:之?后|了)?)[^,，。;；:：!！?？\n]*(?=[,，。;；!！?？\n]|$)"
                   r"|(?<!go ahead )\b(?:and|then|finally|afterwards)\s+(?:run|check|test|have)\b[^,.;:!?\n]*(?=[,.;!?\n]|$)", re.I)
# "PR 12: fix the login", "这个改动：修复登录": what follows the colon is its title to the end of the sentence, not an order
_TITLED = re.compile(r"\b(?:PRs?|pull requests?|MRs?|merge requests?|issues?|tickets?|commits?|diffs?|patch|branch|(?<!small )(?<!quick )(?<!tiny )(?<!simple )changes?|bugs?)\b|(?<![a-z])PR(?![a-z])|提交|(?<!小)(?:改动|修改|变更)|(?:[这那]|最近|刚才|昨天|今天|我)[^,，]{0,3}(?:改动|修改|变更)|分支(?!上)|合并请求|议题|工单|补丁", re.I)
_MEND_VERB = r"(?:修好|修掉|修复|修正|修一下|改好|改快|改掉|解决)(?:它|掉|一下|一点|一些)?"
_MENDS = re.compile(_POLITE + r"(?:fix|patch|correct|solve|repair)\s+(?:it|them|that|this)\s*$|" + _PLEASE + _MEND_VERB + r"\s*$", re.I)
# "make a page", "做个网页": something that is built can only be meant as a change; "做个网站安全检查" is to look
_BUILD = re.compile(
    _POLITE + r"(?:make|build)\s+(?:me\s+|us\s+)?(?:an?|one)\s+(?:[\w-]+\s+){0,4}?"
    r"(?:page|site|website|app|game|tool|script|button|component|widget|plugin|bot)\b(?=\s*$|\s+(?:that|which|where|with|for|to|in|on|using|from)\b)"
    r"|" + _PLEASE + r"(?:做|搭|建|生成)(?:一?[个款]|[出成])[^,，]{0,20}?(?:网页|页面|网站|游戏|应用|小程序|程序|工具|脚本|按钮|插件|组件)(?=\s*$|[能可来用给让把放显支带有])", re.I)
# what is asked for is a text for the person, and what is only talked about
_TELLS = re.compile(
    r"\b(?:summar(?:y|ies)|plans?|reports?|recommendations?|suggestions?|proposals?|analysis|overview|explanation|description|review|notes?|list|table|diagram|design|answer|"
    r"decision|comparison|estimate|options?|findings|emails?|tweet|(?:blog )?posts?|this text|poem|joke|story|letter|sentences?|paragraphs?|wording|grammar|tone|ideas?|candidates?|verification|thoughts|conclusions?|message|issue(?!\s*#?\d))\b|总结|方案|报告|计划|建议|清单|表格|说明|介绍|分析|对比|评审|意见|思路|笔记|大纲|流程图|[段句]话|这[段句]|语法|措辞|语气|成本|诗|笑话|故事|提交信息|提交说明|写[^,，]*邮件|周报|日报|讲清|讲一[下讲]|结论|发现", re.I)
_ASKED = re.compile(r"^\s*(?:should|shall|(?:can|could|may|might|would|will|do|does|did) (?!you\b)|is|are|was|were|has|have)\b"
                    r"|\bwhether\b|要不要|该不该|是否|会不会|是不是|有没有|能不能(?!帮)|可不可以(?!帮)|吗|什么|哪[里些个儿]?|多[少久大长快]|几[个处次天]|([\u4e00-\u9fff])不\1|啥|咋|[么呢不]\W*$|\bwhat (?:would|will|could|might|happens)\b|\bworth\b|\bwhich is\b|\bhow (?:long|much|many|hard|big|risky)\b|还是(?![改把报没不有会很出打卡要换])|[改换删加修][^,，]*还是", re.I)
_REQUEST = re.compile(r"\b(?:can|could|would|will) you\b|\bplease\b|帮我|帮忙|麻烦|请", re.I)
_HOW = re.compile(r"\b(?:how|if|whether|when|should|(?:where|what) to)\b|怎么|如何|怎样", re.I)

# These may start with an edit verb, but report a change, ask to test a flow or ask for prose.
_VERSION = r"v?\d+(?:\.\d+)*(?:[-+][\w.-]+)?"
_NEWS = re.compile(_POLITE + r"update\s+from\b", re.I)
_REPORT_TITLE = re.compile(r"(?:\b(?:summary|report|status|news|quote|example)|摘要|报告|进展|进度|状态|总结|引用|示例)\s*$", re.I)
_QUOTES = ("“”", "‘’", "''", '""', "``")
# Keep a matched pair intact. A colon in a quoted location (auth.py:42:7)
# separates coordinates, not a new clause or a status field.
_QUOTED = "|".join(rf"{left}[^{right}\r\n]+{right}" for left, right in _QUOTES)
_LOCATION = r"已经?定位(?:到|在)\s*"
# A command can have options and paths. Keep it separate from Chinese prose
# describing results ("运行 pytest -q 的结果"). A quoted argument admits
# spaces but still requires a closing quote and a complete command.
_ARGUMENT = r"(?!(?:and|then)\b)[a-zA-Z0-9._/\\=*+-]+"
_QUOTED_ARG = "|".join(rf"{left}[a-zA-Z0-9._/\\:=*+() \t-]+{right}" for left, right in _QUOTES)
# Try the whole --option="value" before consuming --option= as a plain word.
_COMMAND_ARG = re.compile(rf"(?:[-\w]+=)?(?:{_QUOTED_ARG})|{_ARGUMENT}")
# A selector consumes one argument. A flag like -q does not, so the
# trailing "failed" in "pytest -k login -q failed" is still a result.
_SELECTOR = re.compile(rf"(?<!\S)(?:-k|-m|--filter|--keyword|--grep|--match)[ \t]+(?:{_COMMAND_ARG.pattern})(?=\s|$)")
_COMMAND = rf"[a-zA-Z][a-zA-Z0-9._/-]*(?:[ \t]+(?:{_COMMAND_ARG.pattern}))*"
_TEST_STEP = rf"(?:测(?:试)?一下|(?:运行|跑)(?:一下|一遍)?\s*(?:[\u4e00-\u9fff]{{0,8}}测试|{_COMMAND}))"
_STEP_OR_SEPARATOR = re.compile(rf"{_TEST_STEP}|{_LOCATION}(?:{_QUOTED})|{_CLAUSE.pattern}")
_NOT_AN_EDIT = re.compile(
    _POLITE + r"(?:fix\s+(?:(?P<head>looks?|seems?|for)|(?:has\s+)?(?:already\s+)?(?:shipped|deployed|landed)(?=[.!;\s]*$))"
    r"|write\s+(?:what\s+you\s+think|an?\s+article))\b"
    r"|" + _PLEASE + r"(?:修(?:复.{0,32}(?:上线|发布|完成|好了|好啦)|好[了啦])[了啦。！\s]*$"
    r"|改成.{1,32}(?:好看|不错|挺好|很好)|把.+" + _TEST_STEP + r"|写一篇)", re.I)
# A status field describes the preceding clause, even if the clause alone looks imperative.
_OUTCOME = (r"(?:\b(?:failed|passed|succeeded)(?:\s+again)?|"
            r"(?:(?:但(?:是)?|不过|结果|却)\s*)?(?:(?:又|仍然?|还是|再次)\s*)?(?:失败|成功)了?)[.。;；!！\s]*$")
_STATUS = re.compile(r"[,，:：]\s*(?:(?:already\s+)?(?:done|completed?|in progress|shipped|deployed|landed)\b|已|完成"
                     rf"|{_OUTCOME})", re.I)
_FILE_OUTCOME = re.compile(r"(?:文件\s*)?" + _OUTCOME, re.I)

# A simple file name or a relative path, without parent references or patterns.
_PATH_PART = r"\.?[\w-]+(?:\.[\w-]+)*"
_RELATIVE_DIR = rf"(?:\.[/\\])?(?:{_PATH_PART}[/\\])*"
_FILE_STEM = _RELATIVE_DIR + _PATH_PART
# Recognize the same extensionless targets in the command and its limits.
_CONFIG_NAME = r"(?:\.[a-z][\w-]*|[a-z][\w-]*file)"
_FILE_TOKEN = re.compile(rf"\s*{_RELATIVE_DIR}(?:{_PATH_PART}\.\w+|{_CONFIG_NAME})", re.I)
_CHINESE_FILE = re.compile(_RELATIVE_DIR + r"[\u4e00-\u9fff]+\.[a-zA-Z][a-zA-Z0-9_]*", re.A)
# An edit can be followed by a location or a second command, both with
# their own protected objects. A bare "complete" still denotes a status.
# Validate the entire location as one file after stripping a matching pair of quotes.
_DETAIL = re.compile(rf"\s*(?:{_LOCATION}(?P<file>\S.*)"
                     r"|complete\s+(?:the|this|that|a|an|our)\s+(?P<value>[\w.-]+(?:\s+[\w.-]+)*))", re.I)
# In ordinary prose a verb touching a dotfile can be part of its name
# (修复.py). Only a named member disambiguates it here. Standalone config
# orders have a separate, whole-instruction grammar below.
_MEMBER_OF = r"(?:文件)?\s*(?:里面?|中|内)的\s*"
_WITH_EXTENSION = rf"{_PATH_PART}\.[a-zA-Z][a-zA-Z0-9_]*"
_FILE_NAME = _RELATIVE_DIR + rf"(?:{_WITH_EXTENSION}|(?ai:{_CONFIG_NAME})(?={_MEMBER_OF}))"
_FILE_PREFIX = _PLEASE + rf"(?:{_FILE_VERB}|改)\s*"
_CONFIG_PATH = re.compile(rf"(?ai:{_RELATIVE_DIR}{_CONFIG_NAME})")
_CONFIG_START = re.compile(_FILE_PREFIX + r"(?:(?<=\s)|(?!\.))" + _CONFIG_PATH.pattern
                           + rf"(?![a-zA-Z0-9_/\\-]|\.\w|{_MEMBER_OF})")
_FILE_JOIN = re.compile(r"以及|还有|[和与及、]")

# A follow-up test is not part of the target. Strip it only at the very end so
# a description of a test ("再测一下的进展") cannot become an edit.
_FINAL_TEST = re.compile(r"\s*(?:(?:完成[以之]?)?后\s*再?|并|再)\s*" + _TEST_STEP + r"$")
_EXIT_REPORT = re.compile(r"\b(?:exit|return)(?:ed)?\s+(?:with\s+)?(?:code|status)\s+[-+]?\d+\b", re.I)
_BARE_TEST_PATH = re.compile(r"[ \t]+[a-zA-Z_][\w-]*(?=$|[ \t]+-)")
_TEST_COUNTS = re.compile(
    r"(?<!\S)\d+\s+(?:errors?|failures?|warnings?|failed|passed|skipped|deselected|xfailed|xpassed)(?=\s|$)", re.I)
_INI_VALUE = re.compile(r"(?<!\S)(?:-o|--override-ini)[ \t]+[\w.-]+=([^\s]*)")
# A separate instruction after the edit is not a completion report.
_FOLLOW_UP = re.compile(r"\s*完成[以之]?后\s*再?\s*(?:提交|推送|打包|部署|发布)(?!.*[的了])(?P<what>[\w ./-]*)")
_AFTER = re.compile(r"\s*完成[以之]?后\s*(?P<next>\S.*)")
# A protected subject is enough to veto an edit even if its new value is
# unfamiliar. Only a complete action below can override the report checks.
# For scope checks the quoted text is the target, not the delimiters.
# Keep both targets in e.g. 把 login.py 里的重定向修好. Whitespace must
# neither mask the requested edit nor hide the file from a conflicting limit.
_BA_TARGET = (_PLEASE + rf"把\s*(?:(?P<file>{_FILE_NAME}){_MEMBER_OF})?"
              rf"(?P<subject>{_FILE_STEM}|{_QUOTED})\s*")
_DELIVERY = re.compile(_BA_TARGET + r"(?:给|(?:发|转|通知|同步|交)给?)我(?:们)?")
_MEND_TARGET = re.compile(_BA_TARGET + rf"(?:{_MEND_VERB}|修改一下|换掉)")
_DELETE_VERB = r"删[除掉]"
_DELETE = re.compile(_BA_TARGET + _DELETE_VERB + r"(?:一下)?(?:吧)?")
_JOINED_EDIT = re.compile(rf"\s*并\s*(?:更新|{_EDIT_VERB}|{_DELETE_VERB})\s*(?P<value>{_FILE_STEM})")
# In 删除过期缓存, 过 starts a modifier of the object. Keep the past
# marker in 删除过缓存 and the final particle in 删除过期缓存了.
_PAST_MARKER = re.compile(r"了|过(?!期)")
_SUBJECT = re.compile(_BA_TARGET + rf"[改换][成为]\s*(?P<value>#?{_FILE_STEM}|{_QUOTED})?")
# In 修复Python3.11兼容性问题 the dot belongs to a version. Require a
# named defect at the end, not a bare name or an outcome like 修复Python3.11失败.
_DEFECT_END = re.compile(rf"(?:{_WRONG.pattern})\Z", _WRONG.flags)
_VERSION_REPAIR = re.compile(
    _PLEASE + r"修复\s*(?P<product>[A-Za-z][A-Za-z_+-]*)\s*(?P<version>\d+(?:\.\d+)+)\s*"
    r"(?P<issue>[\u4e00-\u9fff]+)(?=\s*(?:[,，。;；!！:：\n]|\.(?=\s|$)|$))")
_IN_FILE = re.compile(_PLEASE + rf"把\s*(?P<file>{_FILE_NAME})(?P<detail>.+)")
_FILE_EDIT = re.compile(
    _FILE_PREFIX + rf"(?P<file>{_FILE_NAME}(?:\s*、\s*{_FILE_NAME})*)"
    r"(?:文件)?(?:\s*(?:[里中]的\s*(?P<member>\w+)|的\s*(?P<subject>\w+)|(?P<tail>[\u4e00-\u9fff]\w*)))?"
    r"(?=\s|[,，。;；!！:：.]|$)")
_FILE_REPORT = re.compile(r"已|完成|上线|进展|进度|情况|结果|完毕|成功|结束|做好|改好了")
# “login.py的结果” can report an outcome. “login.py里的返回结果”
# names something inside the file, unless the clause also reports completion.
_MEMBER_REPORT = re.compile(r"已(?!读)|(?:完成|上线|完毕|成功|结束|做好|改好)(?:了|啦)?$")
# A filename next to Chinese prose can veto an edit (Makefile里的配置).
# Recognizing it does not make the clause an order.
_FILE_PATH = _RELATIVE_DIR + rf"(?:{_WITH_EXTENSION}|(?ai:{_CONFIG_NAME}))"
_NAMED_FILE = re.compile(rf"(?<![\w./\\-]){_FILE_PATH}(?![a-zA-Z0-9_/\\-]|\.\w)")
# After "in" require a filename (package.json, .nvmrc, Dockerfile), never just "progress".
_UPGRADE = re.compile(
    _POLITE + rf"update\s+from\s+(?:(?P<product>[a-z][\w.+-]*)\s+)?(?P<old>{_VERSION})"
    rf"\s+to\s+(?:(?P=product)\s+)?(?P<new>{_VERSION})"
    rf"""(?:\s+in\s+(?P<quote>['"`]?)(?P<file>{_FILE_PATH})(?P=quote))?""", re.I)
# An explicit upgrade can name a purpose. Do not mistake news about
# that upgrade for an order, or include the purpose in the target path.
_PURPOSE = re.compile(r"\s+(?:to|for)(?:\s+[\w+-]+(?:\.[\w+-]+)*)+", re.I)
_REPORTED = re.compile(r"\b(?:is|are|was|were|has|have|had|already|done|completed?|shipped|deployed|landed|in progress|pending|failed|passed|succeeded)\b", re.I)
# Ignore the predicate of a condition, not a status before or after it.
_CONDITION = re.compile(r"\b(?:when|where|if|while|whenever)\s+(?:[\w-]+\s+){1,8}?(?:is|are|has|have)\b(?=\s+\w)", re.I)
_BLOCKED_ACTION = re.compile(r"(?:无法|不能|没法)(?:正常)?(?P<action>发布|上线|完成)")
_REPAIR_ACTION = re.compile(_PLEASE + r"修复(?P<component>\w{0,16})" + _BLOCKED_ACTION.pattern, re.I)

# The only new write case: one list-view order plus one simple limit. Do not infer
# permission from failing to find a conflict in arbitrary text or a compound limit.
_LIST_EDIT = re.compile(
    r"(?:please\s+)?(?:implement|add)\s+pagination\s+(?:in|to|on)\s+(?:the\s+)?list\s+view"
    r"|(?:请|帮我)?给(?:这个|该)?列表(?:页|视图)?加(?:上|一?个)?分页(?:功能)?", re.I)
_LIST_LIMIT = re.compile(
    r"(?:(?:the|these|those)\s+)?tests?|(?:any|every)thing else|the rest|(?:any )?other files"
    r"|测试(?:文件)?|(?:别的|其他|其它|其余)(?:文件)?", re.I)
_UNCLEAR_SCOPE = re.compile(
    r"\b(?:except|outside|besides|but|other\s+than|(?:this|that) part)\b|以外|之外|除了|除.{1,40}外|[这那](?:部分|块|里)", re.I)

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


def _group_depth(depth: int, text: str) -> int:
    """Carry parentheses across clauses, including nested and full-width examples."""
    for mark in re.findall(r"[()（）]", text):
        depth = depth + 1 if mark in "(（" else max(0, depth - 1)
    return depth


def _subject(clause: str, *, in_list: bool = False):
    """Split a verb from a path in an order, never in a list of protected filenames."""
    if not in_list and (repair := _VERSION_REPAIR.match(clause)):
        issue = repair["issue"]
        # The description may name several symptoms. A failure *after* a
        # named defect reports an unsuccessful repair, not another symptom.
        defect = _DEFECT_END.search(issue)
        # 无法完成 describes the defect. Check the rest for a report and
        # retain the complete issue for the protected-target comparison.
        if (defect and defect.start() > 0 and not _FILE_REPORT.search(_BLOCKED_ACTION.sub(" ", issue))
                and not (defect[0] == "失败" and _WRONG.search(issue, 0, defect.start()))):
            return repair
    if edit := _FILE_EDIT.match(clause):
        # 修复.py might itself be a name. A separator or a named member
        # distinguishes it from an instruction to change a dotfile.
        first, more, _ = edit["file"].partition("、")
        if (first.startswith(".") and "." not in first[1:] and (more or not edit["member"])
                and not clause[edit.start("file") - 1].isspace()):
            return None
        report = (_MEMBER_REPORT.search(edit["member"]) if edit["member"]
                  else _FILE_REPORT.search(edit["subject"] or edit["tail"] or ""))
        if not in_list and not report:
            return edit
    # Split the first complete deletion before matching a second verb that
    # could otherwise be swallowed by the filename (把旧按钮删掉并删除样式).
    if (joined := _JOINED_EDIT.search(clause)) and (first := _DELETE.fullmatch(clause, 0, joined.start())):
        return first
    if subject := _SUBJECT.match(clause) or _DELETE.match(clause):
        return subject
    # 把login.py里的重定向修好: the extension runs into the name of a component.
    # Reuse the order grammar. A verb within the file name is not an instruction.
    if not in_list and (where := _IN_FILE.match(clause)) and (order := _ORDER.match(clause)):
        if order.end() > where.end("file"):
            return where
    return None


def _order_start(clause: str, *, in_list: bool = False, protected: _Substrings | None = None):
    """A bare path such as 修复.py stays a name even when a shorter prefix is a verb."""
    # 把a.py改成b.py has both an object and an action despite the lack of spaces.
    if _FILE_TOKEN.match(clause):
        name = clause.strip(" .。;；!！\n")
        in_list = in_list or (protected is not None and name in protected)
        if not _subject(clause, in_list=in_list):
            return None
    return _ORDER.match(clause) or _BUILD.match(clause)


def _direct_edit(action: str):
    """Recognize the same target in an edit alone and an edit followed by a test."""
    if upgrade := _UPGRADE.match(action):
        purpose = action[upgrade.end():]
        # A trailing local limit is checked against the upgrade's targets by
        # _orders. It need not be separated from the action by a comma.
        if limit := _READ_ONLY.search(purpose):
            if _REPORTED.search(purpose[limit.end():]):
                return None
            purpose = purpose[:limit.start()].rstrip()
        if purpose and (not _PURPOSE.fullmatch(purpose) or _REPORTED.search(purpose)):
            return None
        # A purpose cannot disambiguate "team 1 to team 2". Require
        # a file or version syntax even when the reason is given.
        if (upgrade["product"] or purpose) and not upgrade["file"] and not re.match(r"v\d|\d+\.", upgrade["old"], re.I):
            return None
        return upgrade
    # 把重定向修好再测一下 ends in a complete repair before the test.
    # 把用户删除流程再测一下 only names the flow to be tested.
    if repair := _MEND_TARGET.fullmatch(action):
        return repair
    # Use the same path and version syntax as the protected-target check.
    # A prefix or a missing replacement is not a complete edit.
    if direct := _SUBJECT.fullmatch(action):
        return direct if direct["value"] and not _NOT_AN_EDIT.match(action) else None
    return _REPAIR_ACTION.fullmatch(action)


def _bare_words(text: str) -> str:
    """Hide status words in arguments but keep their place in a condition like 'when n is 0'."""
    def mask(arg: re.Match[str]) -> str:
        if arg[0].isalpha():
            return arg[0]
        return " _ " if re.search(r"\w", arg[0]) else " "

    return _COMMAND_ARG.sub(mask, text)


def _next_step(clause: str) -> bool:
    """完成后 introduces a later step. 完成 on its own reports completion."""
    if _FINAL_TEST.fullmatch(clause):
        prose = _bare_words(_SELECTOR.sub(" ", clause))
        return not _WRONG.search(prose) and not _REPORTED.search(prose)
    after = _AFTER.fullmatch(clause)
    if not after:
        return False
    # Check for a result, a question or another edit, not a whitelist of
    # test runners and their switches. "完成后提交失败" is still a report.
    text = after["next"]
    if _ASKED.search(text) or _order_start(text):
        return False
    # In 把失败的测试结果发我 the failure describes the object. Only
    # a complete delivery can make that distinction (发我失败 cannot).
    if _DELIVERY.fullmatch(text):
        return True
    if _WRONG.search(text) or _REPORTED.search(text) or _MEMBER_REPORT.search(text) or _PAST_MARKER.search(text):
        return False
    description = text.partition("的")[2]
    return not _FILE_REPORT.search(description) and not _TELLS.search(description)


def _unquote(word: str) -> str:
    return word[1:-1] if word[0] + word[-1] in _QUOTES else word


def _before_limit(text: str) -> str:
    """A trailing 'without touching X' is neither part of the order nor its result."""
    limit = _READ_ONLY.search(text)
    return (text[:limit.start()] if limit else text).rstrip(" .。;；!！\n")


def _file_result(clause: str, start: int) -> bool:
    """修复src/login.py失败 reports a result. In 修复src/login.py里的登录失败
    the verb and result enclose a named defect, not just a file."""
    if not (outcome := _FILE_OUTCOME.search(_before_limit(clause), start)):
        return False
    def complete(names: list[str]) -> bool:
        return all(name and _NAMED_FILE.fullmatch(_unquote(name)) for name in map(str.strip, names))

    names = clause[start:outcome.start()]
    return complete(names.split("、")) or complete(_FILE_JOIN.split(names))


def _compound_fix(action: str, note: re.Match[str]) -> dict[str, str] | None:
    """A word boundary can be inside a name. Compare 'Fix for the bug' and 'Fix for-loop bounds'."""
    if not note["head"]:
        return None
    name, *rest = action[note.start("head"):].split()
    if name == note["head"] or not re.fullmatch(_FILE_STEM, name):
        return None
    # A named change can still have a status or a protected target.
    detail = _bare_words(" ".join(rest))
    if _REPORTED.search(_CONDITION.sub(" ", detail)) or re.search(r"\b(?:looks?|seems?)\b", detail, re.I):
        return None
    files = (word for word in map(_unquote, rest) if _FILE_TOKEN.fullmatch(word))
    return {"subject": name, "file": "、".join(files)}


def _edit_targets(parts: list[str], i: int) -> dict[str, str | None] | None:
    """None for a report or a test flow, an empty dict for an order with no parsed target."""
    action = parts[i]
    if i + 2 < len(parts) and parts[i + 1] in ",，":
        if detail := _DETAIL.fullmatch(parts[i + 2].rstrip(" .。;；!！\n")):
            if file := detail["file"]:
                target = _unquote(file)
                if target != file:
                    target = re.sub(r"(?::[0-9]+){1,2}\Z", "", target)
                if not _FILE_TOKEN.fullmatch(target):
                    return None
            else:
                target = detail["value"]
                if _REPORTED.search(target):
                    return None
            fields = _checked_edit(action, parts, i + 2)
            if fields is None:
                return None
            # Keep the original edit as well as the second object. A
            # filename must remain a separate target for directory bans.
            fields.setdefault("subject", action.strip())
            fields["file"] = "、".join(filter(None, (fields.get("file"), target)))
            return fields
    return _checked_edit(action, parts, i)


def _checked_edit(action: str, parts: list[str], i: int) -> dict[str, str | None] | None:
    """Check the original order and look past any location already consumed at i."""
    step = ""
    # 完成后再测一下 gives a sequence, while 完成 reports a result. Look
    # past a whole step for a status, regardless of the type of edit.
    if i + 2 < len(parts) and parts[i + 1] in ",，":
        following = parts[i + 2].rstrip(" .。;；!！\n")
        if _next_step(following):
            step = parts[i + 2]
            i += 2
    news = _NEWS.match(action)
    subject = _subject(action)
    if i + 2 < len(parts):
        mark, tail = parts[i + 1:i + 3]
        if _STATUS.match(mark + tail):
            return None
        if mark in ":：" and (step or news or subject):
            tail = tail.strip(" .。;；!！\n")
            if tail and not _READ_ONLY.match(tail):
                return None

    # In 把用户删除流程 or 把文件删除了 the verb alone is only a prefix.
    # A joined edit has its own protected target. A final test has none.
    primary = action.rstrip(" .。;；!！\n")
    if test := _FINAL_TEST.search(primary):
        if not _next_step(test[0]):
            return None
        primary = primary[:test.start()]
    if subject and subject.re is _DELETE:
        tail = primary[subject.end():]
        if not tail:
            return subject.groupdict()
        follow = _JOINED_EDIT.fullmatch(tail)
        if not follow:
            return None
        target = follow["value"]
        if _FILE_REPORT.search(target) or _WRONG.search(target) or _PAST_MARKER.search(target):
            return None
        return subject.groupdict() | follow.groupdict()
    if direct := _direct_edit(primary):
        return direct.groupdict()
    if subject and subject.re is _IN_FILE:
        tail = action[_ORDER.match(action).end():]
        if _FILE_REPORT.search(tail) or _PAST_MARKER.search(tail):
            return None
    if subject and subject.re is _SUBJECT:
        tail = action[subject.end():].rstrip(" .。;；!！\n")
        if _FILE_REPORT.search(tail) and not _FOLLOW_UP.fullmatch(tail):
            return None
    # Check the action alone for news, and with the next step for a flow to
    # exercise. A comma cannot turn a test into a request to edit.
    if news:
        return None
    if note := _NOT_AN_EDIT.match(action):
        return _compound_fix(primary, note)
    if step and _NOT_AN_EDIT.match(action + step):
        return None
    if subject:
        return subject.groupdict()
    # An ordinary edit followed by another step must still respect named limits.
    return {"subject": action.strip()} if step else {}


def _order_parts(sentence: str) -> list[str]:
    """Keep quoted locations and test selectors intact, e.g. pytest -k "login and not slow"."""
    parts = []
    start = 0
    for token in _STEP_OR_SEPARATOR.finditer(sentence):
        if token[1]:  # Only separators split the sentence. Keep the step for the target check.
            parts.extend((sentence[start:token.start()], token[1]))
            start = token.end()
    return [*parts, sentence[start:]]


def _file_overlap(parts: list[str], i: int, start: int, limits: "_Scope", cut: int, checked: str | None) -> bool:
    """A veto only, for an already recognized order. Include both names in
    a rename and bare continuations, but not a later test or example."""
    if not limits.text:
        return False

    action = _FINAL_TEST.sub("", _before_limit(parts[i]))
    # A conjunction can adjoin both names (a.py和b.py). Keep the unsplit
    # target too: Chinese filenames can contain the conjunction themselves.
    target = action[start:].strip()
    # Most orders have one already checked target. Never repeat that check.
    segments = [target] if target != checked else []
    if _FILE_JOIN.search(target):
        segments.extend(_FILE_JOIN.split(target))
    for segment in segments:
        for name in _NAMED_FILE.finditer(segment):
            if _conflicts({"file": name[0]}, limits):
                return True
    # Splitting clauses also splits "edit a.py, b.py and c.py".
    # cut is the first masked limit relative to this clause. A later
    # "and b.py" belongs to that limit, not to "edit a.py" before it.
    while i + 2 < len(parts) and parts[i + 1].lower() in (",", "，", "and") and not _READ_ONLY.search(parts[i]):
        if cut < len(parts[i]):
            break
        cut -= len(parts[i]) + len(parts[i + 1])
        i += 2
        candidate = parts[i][:cut]
        item = _before_limit(candidate).strip()
        if not item:  # Oxford comma
            continue
        item = _unquote(item)
        # A Chinese order can look like a bare name (请修改a.py).
        # Its own clause checks the target, and starts a new list.
        if not _NAMED_FILE.fullmatch(item) or _order_start(candidate, protected=limits.original):
            break
        if _conflicts({"file": item}, limits):
            return True
    return False


def _orders(chunks: list[str], protected: tuple[str, ...]) -> bool:
    """Is a change of the project ordered, and not only asked or talked about ("explain how to add a button")?"""
    # Preserve the detector's single-space masks. Walk their positions
    # once in order instead of searching the original brief for each list.
    t = " ".join(chunks)
    remaining = iter(chunks)
    cut = len(next(remaining))
    offset = 0
    sentences = _SENTENCE.findall(t)
    asks = {s for s in sentences if s.rstrip()[-1:] in ("?", "？") and not _REQUEST.search(s)}
    first = _LAST.sub("", t)
    looks = asks or _WONDERS.search(first) or any(_LOOKS.match(c) or _ASKED.search(c) for s in _SENTENCE.findall(first) for c in _CLAUSE.split(s))
    depth, ordered = 0, False
    scope = _Scope(protected)
    bare = tuple(_unquote(p) for p in protected)
    file_scope = scope if bare == protected else _Scope(bare)
    for s in sentences:
        if s in asks:
            depth = _group_depth(depth, s)
            offset += len(s)
            continue
        talk = titled = named = False     # "how to find and fix": the second verb is as far from an order as the first
        parts = _order_parts(s)
        for i, c in enumerate(parts):
            start = offset
            offset += len(c)
            if _CLAUSE.fullmatch(c):
                talk = talk and (c.lower() == "and" or c == "并且")
                titled = titled or (c in ":：" and named)
                continue
            # Parenthetical text can still signal a review or a question. A verb in
            # an example list, however, cannot by itself authorize the change.
            inside, depth = depth, _group_depth(depth, c)
            mends = _MENDS.match(c.rstrip(" .。;；!！\n"))
            # A config prefix can veto another edit but cannot authorize one.
            # Splitting at a comma loses the result in 修复src/Dockerfile，出现错误.
            config = _CONFIG_START.match(c)
            m = _ORDER.match(c) if config else _order_start(c, protected=scope.original)
            named = bool(_NEWS.match(c) or _TITLED.search(c) or _REPORT_TITLE.search(c))
            told = _TELLS.search(c, m.start() if m else 0)
            if titled and not mends:
                talk = talk or bool(told or _HOW.search(c))
                continue
            broken = m and _WRONG.search(c) and not _REPAIR.search(re.sub("修改", "", m.group(0)))
            if (m and not inside and (not looks or mends)
                    and not (talk or told or broken or _ASKED.search(c) or _WHEN.search(c) or _file_result(c, m.end()))):
                fields = _edit_targets(parts, i)
                if fields is not None:
                    while cut < start + m.end():
                        cut += 1 + len(next(remaining))
                    checked = fields.get("file") if file_scope is scope else None
                    if ((fields and _conflicts(fields, scope))
                            or _file_overlap(parts, i, m.end(), file_scope, cut - start, checked)):
                        return False
                    ordered = ordered or not config
            talk = talk or bool(told or _HOW.search(c))
    return ordered


def _spares(t: str, m: re.Match[str], covered: int, bound: int) -> tuple[int, int, str] | None:
    """Return the object end, scope end and protected text, or None for a blanket ban."""
    start = v.end() if (v := _VERBS.match(t, m.end(), bound)) else m.end()
    end = _OBJECT_ENDS.search(t, start, bound).start()
    stop = _protected_end(t, end) if end >= covered else end
    # A later object can have its own verb: "tests or edit any files". Apply
    # the same scope check to "any files" as to a standalone prohibition.
    named = _AND.split(_VERBS.sub(",", t[start:end]))
    # Cutting "scripts or don't touch tests" just before the second ban
    # leaves a trailing separator, not an empty (unqualified) prohibition.
    if end == bound < len(t) and not named[-1].strip():
        named.pop()
    if stop > end:
        # Keep the original object check and also apply it to continuations such
        # as "(or edit any files)". Empty separators are not blanket bans.
        extra = re.sub(r"[()（）:：，]", ",", t[end:stop])
        # A feature name like 文件上传 is still protected, but its first word
        # alone cannot prohibit all edits. A bare 文件 or 任何文件 still can.
        named.extend(x for x in _AND.split(_VERBS.sub(",", extra))
                     if re.search(r"\w", x) and not _COMPOUND_NAME.fullmatch(x.strip()))
    # "and" can start a new order ("and fix the footer"). If it continues the
    # ban with a universal object instead, include that object in the scope check.
    if end < bound and t[end].isspace() and (verb := _VERBS.match(t, end, bound)):
        tail = t[verb.end():_OBJECT_ENDS.search(t, verb.end(), bound).start()].strip()
        if re.match(r"(?:any|every|all\b|nothing\b)", tail, re.I):
            named.append(tail)
    # Keep the inner object's word boundary too: in 别改甲别改src/ the
    # directory must still be recognized as "src", not "甲别改src".
    scope = t[m.end():stop].strip()
    # In "其他的不要改" the object precedes the verb. Keep it for the same
    # path and pattern checks as an object following the verb. _BEFORE
    # matches a two-character label and up to twelve more characters.
    if not "".join(named).strip() and (before := _BEFORE.search(t, max(0, m.start() - 14), m.start())):
        return end, stop, before[0] + scope
    for obj in named:
        name = re.sub(r"[*`_]", "", obj)
        if not _REST.search(name) and _ALL.match(name):
            return None
    return end, stop, scope


def _protected_end(t: str, end: int) -> int:
    """Keep examples and lists in the scope, without hiding them from the order detector."""
    depth = 0
    in_list = False
    for boundary in _OBJECT_ENDS.finditer(t, end):
        # An annotation can contain its own list, punctuation or nested examples.
        inside, depth = depth, _group_depth(depth, boundary[0])
        if inside or depth:
            continue
        end = boundary.start()
        more = _AND.match(t, end) or _CLAUSE.match(t, end)
        if not more:
            break
        in_list = in_list or more[0] in ":："
        start_next = more.end()
        # An Oxford comma can be followed by another name or a complete command.
        if join := _AND.match(t, start_next):
            start_next = join.end()
        # Require a separate verb in a follow-up step. "test-only versions" is a noun phrase.
        if _CHECK_STEP.match(t, more.end()) or _LIST_EDIT.match(t, start_next) or _READ_ONLY.match(t, start_next):
            break
        # A conjunction can be part of the order ("go ahead and fix").
        # Look ahead one more clause, not through the rest of the brief.
        separator = _CLAUSE.search(t, start_next)
        if separator:
            separator = _CLAUSE.search(t, separator.end())
        after = t[start_next:separator.start() if separator else len(t)]
        if _order_start(after, in_list=in_list):
            break
    else:
        end = len(t)  # Also retain the contents of an unfinished annotation.
    # Keep a possible filename wildcard even though it also ends a sentence.
    if t.startswith("?", end):
        end += 1
    return end


def _objects(fields: dict[str, str | None]):
    """A Chinese list separator can join file names within one clause."""
    for key, word in fields.items():
        if word and key != "quote":
            if key in ("value", "subject"):
                word = _unquote(word)
            for part in word.split("、") if key == "file" else (word,):
                yield key, part.strip()


class _Substrings:
    """Keep substring checks exact without scanning all of a list per query."""

    def __init__(self, text: str):
        self.text = text
        self.chars = set(text)
        self.queried = False
        self.edges: list[dict[str, int]] = []

    def __contains__(self, word: str) -> bool:
        if len(word) > len(self.text) or not self.chars.issuperset(word):
            return False
        if not self.queried:  # An ordinary single-file order needs no index.
            self.queried = True
            return word in self.text
        if not self.edges:
            self._build()
        state = 0
        for char in word:
            state = self.edges[state].get(char, -1)
            if state < 0:
                return False
        return True

    def _build(self) -> None:
        # A suffix automaton indexes all substrings in linear space. Each
        # state groups substrings ending at the same positions. Its link
        # points to the next shorter suffix with different end positions.
        edges, link, length = self.edges, [-1], [0]
        edges.append({})
        last = 0
        for char in self.text:
            state = len(edges)
            edges.append({})
            link.append(0)
            length.append(length[last] + 1)
            parent, last = last, state
            while parent >= 0 and char not in edges[parent]:
                edges[parent][char] = state
                parent = link[parent]
            if parent < 0:
                continue
            old = edges[parent][char]
            if length[parent] + 1 == length[old]:
                link[state] = old
                continue
            # Split the shared suffix from the longer strings in old.
            clone = len(edges)
            edges.append(edges[old].copy())
            link.append(link[old])
            length.append(length[parent] + 1)
            link[state] = link[old] = clone
            while parent >= 0 and edges[parent].get(char) == old:
                edges[parent][char] = clone
                parent = link[parent]


class _Scope:
    """Index a brief's protected names once, across all orders and all their files."""

    def __init__(self, protected: tuple[str, ...]):
        # A clause cannot span a newline, so a list entry cannot match
        # the end of one protected object and the start of another.
        self.original = _Substrings("\n".join(protected))
        # A ban outside the code ("不动代码以外的") leaves the code itself editable.
        text = " ".join(p for p in protected if not re.fullmatch(_SOURCE_NOUN + r"[以之]外的?", p))
        text = text.casefold().replace("\\", "/")
        self.text = text
        self.fragments = _Substrings(text)
        self.unclear = bool(_UNCLEAR_SCOPE.search(text))
        self.versions = "版本" in text or bool(re.search(r"(?<![a-z])versions?(?![a-z])", text))
        single_file = _FILE_TOKEN.fullmatch(text) if text.isascii() else _CHINESE_FILE.fullmatch(text)
        self.single = text.rsplit("/", 1)[-1].strip("_") if single_file else None
        self.pattern = bool(text) and not re.fullmatch(r"""[\w\s.,，、:：()（）/'"`-]+""", text)
        self.files = set(re.findall(r"[\w.-]+", text))
        # Keep "tests.toml" distinct from the type "toml" when comparing
        # the words of a target such as test_config.toml.
        self.names = set(re.findall(r"[^\W_]+(?:\.[^\W_]+)*", text))
        self.pairs = set(re.findall(r"(?=([\u4e00-\u9fff]{2}))", text))


def _conflicts(fields: dict[str, str | None], scope: _Scope) -> bool:
    """Compare the target, not the follow-up test. Treat overlapping names conservatively."""
    if scope.unclear or ((fields.get("old") or fields.get("version")) and scope.versions):
        return True
    for key, word in _objects(fields):
        name = word.casefold().replace("\\", "/")
        if key == "product" and name.isascii():
            # Go and Django are unrelated. A version can follow the
            # product directly, as in Python3.12 or Go1.22.
            if re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z])", scope.text):
                return True
            continue
        target = name
        if key in ("file", "subject", "value") and _FILE_TOKEN.fullmatch(name):
            path = name.removeprefix("./").split("/")
            # Protect the file, not a shared directory. Keep the overlap
            # checks below when both names can contain Chinese prose.
            if scope.single is not None and (scope.single.isascii() or name.isascii()):
                if any(scope.single == part.strip("_") for part in path):
                    return True
                continue
            # A ban can name the file without its directory, or just the directory.
            target = path[-1]
            if scope.pattern or target in scope.files or scope.names.intersection(path):
                return True
            if any(part in scope.names or part + "s" in scope.names for part in re.findall(r"[^\W_]+", name)):
                return True
        # Preserve embedded names (尤其是login.py) and shared Chinese
        # terms (首页标题 / 标题文字) as vetoes even in mixed lists.
        if target in scope.fragments or scope.pairs.intersection(re.findall(r"(?=([\u4e00-\u9fff]{2}))", name)):
            return True
    return False


def _join_examples(t: str) -> str:
    """Keep possible inline examples under their limit for both scope and order checks."""
    t = _INLINE_STOP.sub(r"\1 or", t)
    if "." not in t or not _READ_ONLY.search(t):
        return t
    sentences = _SENTENCE.findall(t)
    for i, s in enumerate(sentences[:-1]):
        if not s.endswith(".") or not _READ_ONLY.search(s):
            continue
        after = sentences[i + 1].lstrip(" \t")
        if not after or after[0].isspace():
            continue
        # A new instruction can start in lower case. Only explicit example
        # markers (already joined above) can take precedence over a command.
        title = (":" in after or "：" in after) and _TITLED.search(after)
        if title or _REQUEST.match(after) or _READ_ONLY.match(after) or _LOOKS.match(after) or _order_start(after):
            continue
        # Look at the whole token. A path or a filename (even "a.c.") ends a
        # sentence, whereas initials and a list introduction can continue it.
        _, comma, last = s[:-1].rpartition(",")
        words = last.split()
        if not words:
            continue
        word = words[-1]
        initials = re.fullmatch(r"(?:[A-Z]\.)+[A-Z]", word)
        example = comma and len(words) == 1
        filename = "." in after.split(maxsplit=1)[0].rstrip(".")
        if initials or (word.isalpha() and (example or filename)):
            sentences[i] = s[:-1] + " or "
    return "".join(sentences)


def _test_arguments_only(step: str, compact_path: bool) -> bool:
    """Do not let a directory's final period introduce another sentence."""
    # _FINAL_TEST already checked the syntax. A bare word can be a
    # subcommand, option value or directory. Only require a marked
    # continuation (option, quote or path) at an ambiguous sentence end.
    # Keep the selector in place as an option, including its single value.
    command = _INI_VALUE.sub("--", _SELECTOR.sub("--", step))
    if _TEST_COUNTS.search(re.sub(_QUOTED_ARG, "_", command)):
        return False
    after_dot = False
    args = _COMMAND_ARG.finditer(command)
    next(args, None)  # executable
    option = False
    for token in args:
        arg = token[0]
        if not re.match(r"-[-a-zA-Z]", arg) and _unquote(arg) == arg:
            # status=1 is a result field, --status=1 is an option.
            if "=" in arg:
                return False
            path = arg in (".", "..") or re.search(r"[/\\*]", arg) or _NAMED_FILE.fullmatch(arg)
            if not path:
                # An unseparated verb and directory can also name a file.
                # Never grant a new edit on the strength of trailing prose.
                if after_dot or compact_path and not (option and arg.isdecimal()):
                    return False
        option = arg.startswith("-") and "=" not in arg
        # The first word of a report can touch the period after a slash.
        after_dot = arg.endswith(".") or bool(re.search(r"[/\\]\.\w+$", arg))
        # A standalone directory value can precede another path
        # (--rootdir=. tests), but not a sentence or count (3 errors).
        if after_dot and re.fullmatch(r"(?:--?[\w-]+=)?\.{1,2}", arg):
            after_dot = not _BARE_TEST_PATH.match(command, token.end())
    return True


def _config_mode(left: str, right: str, limit: str) -> str:
    """One complete config command, with a single, independent limit."""
    # A line break may follow the punctuation. Keep a leading dot on
    # the next line: .修复src/Dockerfile is a name, not a command.
    separator = r"(?:[,，。.;；!！]|\r?\n)"
    if left.strip():
        if right.strip() not in ("", "。", ".", "!", "！", ";", "；"):
            return ""
        order = re.fullmatch(rf"(.+?){separator}[ \t\r\n]*", left)
    else:
        order = re.fullmatch(rf"{separator}[ \t\r\n]*(\S.*?)[。.;；!！]?", right.rstrip())
    if not order:
        return ""
    action = order[1].strip()
    head = re.match(_FILE_PREFIX, action)
    if not head or not _ORDER.match(action):
        return ""
    if action.startswith(".", head.end()) and not action[head.end() - 1].isspace():
        return ""  # 修复.py may be a filename. Leave member edits to the ordinary grammar.
    # A comma may introduce another filename or an explicit final test
    # step. Never ignore a trailing status report or another instruction.
    target = action[head.end():].replace("，", ",")
    files, comma, step = target.rpartition(",")
    step = step.strip()
    test = comma and _FINAL_TEST.fullmatch(step)
    if test:
        # The command grammar admits periods in paths, including ../tests.
        # A word followed by a period and more prose ends the instruction
        # ("pytest -q failed. Exit code 1"). Ignore quoted arguments here.
        prose = re.sub(_QUOTED_ARG, "_", step)
        # A reported exit code is a result even after a directory, where
        # the last period could also be part of the path ("../tests/.").
        if (re.search(r"\w\.+\s", prose) or _EXIT_REPORT.search(prose)
                or not _next_step(step.rstrip(" .。;；!！"))):
            return "read"
        target = files.rstrip()
    names = [s.strip() for s in re.split(rf"{_FILE_JOIN.pattern}|,", target.removesuffix("文件"))]
    if not any(_CONFIG_PATH.fullmatch(s) for s in names):
        return ""
    if not all(s.isascii() and _NAMED_FILE.fullmatch(s) for s in names):
        return ""
    # Only the first target can touch the verb. A later comma or list
    # separator makes the next name independent.
    compact_path = not action[head.end() - 1].isspace() and ("/" in names[0] or "\\" in names[0])
    if test and not _test_arguments_only(step.rstrip(" ."), compact_path):
        return "read"
    # No arbitrary prose in the limit either. A list of examples can
    # contain a verb-like filename, and is never an independent order.
    if not limit:
        return "read"
    name = _unquote(limit)
    # Accept an unambiguous Chinese basename with an extension (docs/说明.md),
    # without treating prose attached to an ASCII name as another file.
    if not (_LIST_LIMIT.fullmatch(limit) or _CHINESE_FILE.fullmatch(name)
            or re.fullmatch(_FILE_STEM + r"[/\\]?", name, re.A)):
        return "read"
    scope = _Scope((name,))
    return "read" if _conflicts({"file": "、".join(names)}, scope) else "write"


def _limits(t: str) -> tuple[str, str]:
    """-> ("read" or "write" when a phrase about what may change decides it, that phrase), else ("", "")."""
    matches = _READ_ONLY.finditer(t)
    first = next(matches, None)
    if first is None:
        return "", ""

    # Keep the original order detector's input: removing extra clauses can hide
    # a request to review or explain and turn a read into a write. The end of
    # the masked object (at) can precede the end of its examples (covered).
    scopes, left = [], []
    covered = at = 0
    outside, named_target = 0, False
    last = ""
    m = first
    while m:
        # Even inside a previous object, an explicit ban on all files wins.
        if re.match(r"read|只|change nothing", m.group(0), re.I):
            return "read", m.group(0)
        following = next(matches, None)
        mask = m.start() >= at and not _ONLY_OF_ALL.match(m.group(0))
        # Scan a whole range once for its scope and once for masking. For
        # other bans inside that range only recheck their own objects, so
        # an embedded "don't edit any files" still wins.
        bound = following.start() if following and m.start() < covered and not mask else len(t)
        spared = _spares(t, m, covered, bound)
        if spared is None:
            return "read", m.group(0)
        end, stop, scope = spared
        # Only a name outside a limit can be a separate edit target.
        if not (mask or last or named_target):
            named_target = bool(_NAMED_FILE.search(t, outside, m.start()))
            outside = max(outside, end)
        if m is first and following is None:
            # Require one complete order on one side and nothing else on the other.
            prefix, suffix = t[:m.start()], t[end:]
            before, after = (s.strip(" \t\r\n.,，。;；!！") for s in (prefix, suffix))
            if not (before and after) and _LIST_EDIT.fullmatch(before or after):
                return ("write" if _LIST_LIMIT.fullmatch(scope) else "read"), m.group(0)
            # The protected examples (stop) may include a verb-like filename.
            # Only the independent object ending at end can grant a config edit.
            if mode := _config_mode(prefix, suffix, t[m.end():end].strip()):
                return mode, m.group(0)
        if scope:
            scopes.append(scope)
        covered = max(covered, stop)
        if mask:
            left.append(t[at:m.start()])
            at, last = end, last or m.group(0)
        m = following

    protected = tuple(scopes)
    if not last:
        # "never touch X" / "别动 X" alone normally falls through to the general verb
        # check. For the ambiguous cases above, only veto a write, never grant one.
        # The general check would count a verb in a protected name (delete.py).
        named_verb = any(_WRITE.search(part) or _WEAK.search(part) for part in protected)
        named_target = named_target or _NAMED_FILE.search(t, outside)
        ambiguous = named_verb or named_target or _STATUS.search(t) or any(
            _NEWS.match(c) or _NOT_AN_EDIT.match(c) or _subject(c) or _CONFIG_START.match(c) or _LIST_EDIT.search(c)
            for s in _SENTENCE.findall(t) for c in _CLAUSE.split(s))
        if ambiguous and not _orders([t], protected):
            return "read", first.group(0)
        return "", ""
    left.append(t[at:])
    if _orders(left, protected):
        return "write", last
    return "read", last


def infer_mode(text: str) -> tuple[str, str]:
    """-> (mode, why). mode is "read" or "write"; why names the words that decided it (or that none did)."""
    t = text or ""
    mode, words = _limits(t)
    # Rejoining possible examples can extend a ban, never authorize an edit.
    # The original sentence may say that "fix login" is a title for review.
    if mode != "read" and _READ_ONLY.search(t) and (joined := _join_examples(t)) != t:
        restriction, why = _limits(joined)
        if restriction == "read":
            mode, words = restriction, why
    if mode:
        return mode, f"says read-only ({words!r})" if mode == "read" else f"asks for a change, with a limit ({words!r})"
    m = _WRITE.search(t) or _weak_edit(t) or _built(t)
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
