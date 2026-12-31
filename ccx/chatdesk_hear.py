"""What a sentence asks for besides the task itself: who does it, who reviews, whom to leave out, split or not, fast or
cheap, "tell me first". Fixed rules, no model call; text in, a `wish` out (the shared interface's word for it).

An order is a clause that says nothing else: "Codex 写", "Claude reviews", "别用 Codex". Only such clauses that name an AI, and
"no review" once it counts (not when it had to be asked about, nor in a list or the middle of a sentence that says what
is to be done), are left out of the task; everything else stays in it letter by letter ("in a hurry" is noted, and
stays). A few longer forms count too, at the beginning: "让 Codex 把…", "have Codex fix the …" says who does it (and stays in the task). Every
other name or model is asked about, unless it plainly is a part of the task ("the Codex log", "what Codex wrote", a name in
quotes). Whatever word of an AI is neither heard nor asked about is told of (`in_task`), but for what stands in quotes and for
"cursor", "cc", "o3" and "astra", which mostly mean something else. When in doubt: ask.

A part of the chat page, not of ccx: whoever works through the command line or the job tools says who does what outright."""
from __future__ import annotations

import re

# what people call them; a model word names its company too
_CLAUDES = r"(?:opus|sonnet|haiku|fable)(?:[- ]?\d[\d.-]*)?"
_GPT = r"(?:chat)?gpt[- ]?\d[A-Za-z0-9.-]*"
_NUMBER = r"[\s-]?(?P<claude3>\d[\d.-]*(?:[\s-]*(?:opus|sonnet|haiku|fable))?)(?!\.?\d|\s*(?:[个天次条项件张秒点号字行步页]|分钟|小时))"
_WITH = r"[\s-]{0,3}(?:的|用|with\b|using\b)?\s{0,3}"
NAMES = {
    "claude": rf"claude(?:[\s-]*code)?(?:{_WITH}(?P<claude>{_CLAUDES})|{_NUMBER})?|(?P<claude2>{_CLAUDES})|克劳德|anthropic|cc",
    "codex": rf"codex(?:-cli)?(?:{_WITH}(?P<codex>{_GPT}))?|(?P<codex2>{_GPT}|astra|o[1345](?:-(?:mini|pro))?)|(?:chat)?gpt|open\s?ai",
    "antigravity": r"(?:google\s*)?antigravity|gemini(?:-cli)?(?:[\s-]*(?P<antigravity>\d[\d.]*(?:[\s-]*(?:pro|flash))?|pro|flash))?|反重力",
}
OTHERS = r"kimi|qwen|千问|通义|copilot|grok|deep\s?seek|豆包|智谱|glm(?:-?[\d.]+)?|minimax|mistral|llama|混元|文心|元宝|cursor"
_NAME = re.compile(r"(?<![A-Za-z0-9_./\\-])(?:" + "|".join(f"(?P<is_{a}>{p})" for a, p in {"other": OTHERS, **NAMES}.items()) + r")(?![A-Za-z0-9_/\\-]|\.[A-Za-z])", re.I)
_ANY = re.sub(r"\(\?P<\w+>", "(?:", "|".join([*NAMES.values(), OTHERS]))
_BEFORE_SLASH, _BEHIND_SLASH = re.compile(rf"(?<![A-Za-z0-9_./\\-])(?:{_ANY})$", re.I), re.compile(rf"(?:{_ANY})(?![A-Za-z0-9_\\-]|\.[A-Za-z])", re.I)
# the bare words, wherever they stand ("codex_log.py", "Codex-only")
_TRACE = re.compile(r"(?<![A-Za-z])(?:claude|codex|gemini|antigravity|(?:chat)?gpt|open\s?ai|anthropic|copilot|deep\s?seek|minimax|mistral|(?:opus|sonnet|haiku|fable|kimi|qwen|grok|glm|llama)(?![A-Za-z]))|"
                    r"克劳德|反重力|千问|通义|豆包|智谱|混元|文心|元宝", re.I)
_A_WORD = re.compile(r"cursor|cc|o\d.*|astra", re.I)                          # mostly something else: names somebody only where one is meant
_POEM = re.compile(r"haiku|sonnet|fable", re.I)
_A_POEM = re.compile(r"(?:\b(?:write|compose|draft|generate|print)(?: me)?(?: (?:an?|the|one|two|short|little)){1,3}|[写作印](?:一|两|几)?[首篇个段])\s*$", re.I)     # "write a haiku"


def _rx(*patterns: str) -> re.Pattern:
    """`@` stands for a name (one \\0 in place of every name before matching)."""
    return re.compile("|".join(f"(?:{p})" for p in patterns).replace("@", "\0"), re.I)


_S = r"(?:嗯|呃|啊|那|这次|就|请|麻烦|帮我|你|然后|最后|再|[写做改修干弄]完了?(?:以后|之后|后)?|so|ok(?:ay)?|please|and|then|\s){0,8}"
_E = r"(?:吧|呗|哈|啊|就行|就好|就可以|即可|please|this time|\s){0,4}"
_HELP = r"(?:来|去|负责|帮我|帮忙|\s){0,4}"
_DOES = r"(?:写|做|改|修|干|弄|搞)(?:代码|这个|它)?"
_DO_IT = r"(?:write|do|code|build|implement|fix|handle)(?: it| this| the code)"
_CHECK = r"(?:把把关|把一下关|把个关|审|复审|审查|审核|复核|检查|把关|验收|过一遍|过一下|过目)(?:一下|一遍|一次)?(?:代码|改动|它)?"
_THE = r"(?: it| this| the code| the changes?| everything)?"
_DO = _rx(rf"{_S}只?(?:让|叫|请|由|交给|派给|用|换|换成)?\s*@{_HELP}{_DOES}{_E}", rf"{_S}(?:由|交给|派给|用)\s*@{_E}", rf"{_S}@ (?:writes?|codes?|does|builds?|implements?|fixes)(?: it| this| the code)?{_E}",
          rf"{_S}(?:let|have) @ {_DO_IT}{_E}", rf"{_S}(?:get|ask) @ to {_DO_IT}{_E}", rf"{_S}(?:use|using|with|(?:written|done) by) @{_E}")
_REVIEW = _rx(rf"{_S}(?:让|叫|请|由|给|交给|用|换|换成)?\s*@{_HELP}{_CHECK}{_E}", rf"{_S}@ (?:reviews?|checks?){_THE}{_E}", rf"{_S}(?:let|have) @ (?:review|check){_THE}{_E}",
              rf"{_S}(?:get|ask) @ to (?:review|check){_THE}{_E}", rf"{_S}reviewed by @{_E}", r"\s*[写做改修干弄]完了?(?:以后|之后|后)?\s*(?:再)?(?:让|叫|请|给)\s*@\s*(?:帮我)?(?:看看|看一下|看一眼|看一遍|瞅一眼|瞅瞅)" + _E)
_ONLY = _rx(rf"{_S}只(?:能|许|准)?(?:用|要)\s*@{_E}", rf"{_S}(?:only use|use only|only|just) @{_E}", rf"{_S}@ only{_E}")          # and nobody else takes part
_NO = r"(?:别再|不要再|别|不要|不用|don['’]?t|do not|never)"
_BAN = _rx(rf"{_S}{_NO}\s*(?:用|找|use)?\s*@\s*(?:了|参与)?{_E}", rf"{_S}(?:not|no) @{_E}", rf"{_S}除了\s*@\s*(?:以外|之外)?\s*(?:谁|哪家|别的|其他)?都(?:行|可以){_E}",
           rf"{_S}(?:use )?any(?:one|body| ai| agent) (?:but|except) @{_E}")
_BAN_DO = _rx(rf"{_S}{_NO}\s*(?:让|叫|用|找)\s*@{_HELP}(?:{_DOES}|碰|参与)\s*了?{_E}", rf"{_S}{_NO} (?:let|have) @ (?:{_DO_IT}|touch (?:it|this)){_E}")
_NOT_REVIEW = _rx(rf"{_S}(?:{_NO}|不需要|无需|不必|跳过)\s*(?:让|叫|找|用)?\s*@{_HELP}{_CHECK}\s*了?{_E}", rf"{_S}(?:{_NO} (?:let|have|need)|without|skip|no) @(?: to)? (?:review|check)(?:ing)?{_THE}{_E}")
# at the beginning, with the task behind it
_LEAD = _rx(rf"{_S}只?(?:让|叫|请|用)\s*@{_HELP}(?:把(?!把?关|一下关|个关)..+|给(?!的|了|出|过)[^的]{{1,20}}(?:加|写|做|补|换|修)..+|(?:修|改|写|做|加|删|查|看|检查|审|补|优化|整理|翻译|解释|分析)(?:一下|一个|个|掉).+|"
            r"(?:修复|修(?!改|订)|改(?!动|名)|重构|重写)[^的后时更才就会能自只不再都过]{2,})",
            rf"{_S}(?:(?:can|could) you )?(?:(?:let|have) @|(?:get|ask|use) @ to) (?:fix|add|write|build|make|refactor|rewrite|implement|create|update|change|remove|rename|move|clean up|translate|explain|"
            r"review|check|find|look at|investigate|document|migrate|upgrade) (?:the|an?|my|our|this|that|these|those|all) \S.*")
_THING = r"(?:api\b|sdk\b|mcp\b|接口|适配器|插件|日志|文档|命令|设置|配置|对话|会话|记录|解析|输出|支持|集成|别名|图标|按钮)"
_TOPIC = _rx(rf"\s*(?:的\s*{_THING}|['’]s (?:\w+ )?(?:adapter|plugin|log|doc|setting|config|session|parser|output|api|icon|button)s?\b|{_THING}|"
             r"adapters?\b|plugins?\b|logs?\b|docs?\b|settings?\b|config|sessions?\b|parser|output|integration|"
             r"(?:之前|刚才|昨天|上次|已经|刚|又)?[写做改修弄搞干加提留删审查](?:过|了|好|完|出来|下来?)*的(?!时候)|(?:wrote|made|did|broke|fixed|added|changed|left)\b)")
# a name behind one of these is meant, whatever follows it: "用 Opus 模型", "don't use the Codex CLI"
_VERB = r"(?:use|using|with|let|have|get|ask|not|no|without|by|prefer|pick|choose|try|want|avoid|avoiding)"
_MEANT = re.compile(rf"(?:[用让叫请由找换选别要](?:成|个|一个)?|\b{_VERB}(?: (?:the|my|our|an?))?)\s*$", re.I)
# somebody is named, and later nobody: "算了别用它了"
_CHANGED = re.compile(r"算了|(?:别|不|不要|别再)(?:用|让|找|叫)它|换(?:成)?(?:一?个)?\s*(?:人(?!物)|ai|模型|别人|别家|别的\s*(?:ai|模型|家|人|来|吧|$)|来|吧|$)|换一?家|(?:让|叫|请|找|用|给)别(?:家|人|的\s*(?:ai|模型))\s*(?:来|做|写|改|弄|干|吧|$)|(?:one|ai|model) instead|different (?:one|ai|model)|\b(?:actually|never ?mind|scratch that|on second thought|(?:don['’]?t|not) (?:use|let|have) (?:it|him|them)|someone else|another one)\b", re.I)
_THEIRS = _rx(rf"\0\s*(?:的|这个|模型|model|cli|\s){{1,4}}{_HELP}(?:{_DOES}|{_CHECK}){_E}")             # "Claude 模型写"
_READS = _rx(r"审(?!批)|复核|核[对查实]|核一|查(?!询)|看(?!板)|把.{0,4}关|过[一几]?[遍下眼]|过目|验收", r"(?<![A-Za-z])(?:review|check|find|look at|investigate|cr(?![A-Za-z]))")         # perhaps the review that is wanted
_PAIR = re.compile(r"\0\s*(?:和|或者?|与|跟|还是|、|/|&|and\b|or\b)\s*(?=\0)", re.I)

# -- the orders that name nobody
_SO = r"(?:这次|这个|这件|这活|就|也|都|请|先|please|\s){0,4}"
_ORDERS = [(k, v, _rx(p)) for k, v, p in (
    ("split", True, rf"{_SO}(?:让)?(?:[你他它]们)?(?:分工|分头|分开|拆开(?:来|同时)?|几家一起|[拆分]成[两二三四几\d]\s*(?:块|份|部分|件|半))(?:来|同时)?(?:做|干|弄|搞){_E}|{_SO}(?:split|divide) the work(?: up)?{_E}"),
    ("split", False, rf"{_SO}(?:不要|别|不用)(?:分工|分头)(?:做|干)?{_E}|{_SO}don['’]?t split the work(?: up)?{_E}|(?:just )?one (?:ai|agent) only"),
    ("no_review", True, rf"{_SO}(?:不用|不要|别|不需要|不必)(?:再|另外|另请|找?别人|别家|找人|请人)*(?:来)?(?:审查?|复审)了?{_E}|{_SO}(?:还是)?[不别]审了?{_E}|(?:with )?no review(?: needed)?{_E}|"
                        rf"{_SO}skip (?:the )?review{_E}|without (?:a )?review{_E}"),
    ("pace", "fast", rf"(?:这次|这个|这件)(?:要|得|尽量)?快(?:点|一点|些)?{_E}|尽快(?:做|弄|搞|完成)?{_E}|赶时间|很急|(?:i'?m )?in a hurry|asap|as fast as you can|it'?s urgent"),
    ("pace", "cheap", rf"(?:这次|这个|这件)(?:要|尽量)?省(?:着)?(?:点|一点|些)(?:用)?\s*(?:token|额度|钱)?{_E}|(?:尽量)?省(?:点|一点|些)?\s*(?:token|额度|钱){_E}|用(?:最)?便宜的{_E}|"
                      rf"keep it cheap|do it cheaply|save (?:tokens|quota|money)|use the cheapest(?: one| model)?{_E}"),
    ("pace", "best", rf"(?:这次)?用最(?:好|强)的(?:模型|来|做)*{_E}|质量(?:第一|优先)|use the (?:best|strongest)(?: one| model)?{_E}|best quality"),
    ("tell_first", True, rf"{_SO}(?:先说说|先讲讲|先说(?:一下|下)?)(?:你的|你)?(?:打算|想法|思路|计划|方案)?{_E}|先(?:给我?|出)(?:个|一个)?(?:方案|计划){_E}|先别动手{_E}|"
                         rf"{_SO}tell me (?:the plan |your plan |what you(?:'ll| will| plan to) do )?first{_E}|{_SO}(?:show|give) me (?:the|a|your) plan first{_E}|plan first"))]
# -- what is asked back before anything else: a job in parts, a job for later, one that goes on, one that wipes a project
_DIVIDE = _rx(next(rule.pattern.replace("\0", "@") for key, value, rule in _ORDERS if key == "split" and value),
              rf"{_S}(?:split|divide) (?:it|this|the (?:work|job))(?: up)?(?: in(?:to)? (?:\w+ )?(?:two|three|half|halves|parts|pieces|jobs))?(?: between (?:them|you|both))?{_E}",
              rf"{_S}(?:in|into) (?:two|three|four|\d) (?:parts|pieces|halves|jobs){_E}")
_DIVIDE_IT = _rx(rf"{_S}(?:把?(?:它|这个|这件(?:活|事)?)\s*)?[拆分]成?[两二三四几\d]\s*(?:块|份|部分|件|半){_E}")          # perhaps the page: only where each part has a name
_ACTS = {"writes": "write", "does": "do", "builds": "build", "handles": "handle", "takes": "take", "adds": "add", "fixes": "fix", "makes": "make", "codes": "code", "updates": "update"}
_PART = _rx(rf"{_S}(?:让|叫|请|由)?\s*(?:@|另外?一?[个家半]|一[个家半])\s*{_HELP}(?P<zh>(?![审查看验]|检查|复核|把关|review)(?:{_DOES}(?!{_E}$).+|[^a-z\s].+))", rf"{_S}(?:@|(?:the )?(?:other|second) one|the other|one) (?P<act>{'|'.join(_ACTS)}) (?P<en>.+)",
            rf"{_S}(?:@|(?:the )?(?:other|second) one|the other|one) (?P<np>(?:the|an?|my|our|its|all|both) .+)")
_HOUR = r"(?:\d{1,2}|[一二三四五六七八九十两]{1,3})\s*(?:点|时)(?:钟|半|整|[\d一二三四五六七八九十]{1,3}分?)?"
_PART_OF_DAY = r"(?:早上|上午|中午|下午|傍晚|晚上|凌晨|半夜|夜里)"
_IN_A_WHILE = r"(?:再?过|等)?\s*(?:\d+|半|[一二三四五六七八九十两几])\s*个?(?:半)?(?:小时|钟头|分钟|天)(?:以?后|之后)?"
_TOMORROW = r"(?:今[晚夜]|明[天早晚]|后天|下?(?:周|星期|礼拜)[一二三四五六日天末])"
_DAY = rf"(?:(?:{_TOMORROW}|今[天儿](?=\s*(?:{_PART_OF_DAY}|{_HOUR}))|{_PART_OF_DAY}|周末|{_IN_A_WHILE}|{_HOUR}|等(?:一?会儿?|一下)|晚[点些]|迟点|稍后)\s*){{1,5}}"          # at least one word of time
_SURELY = rf"(?=\s*(?:今[天儿]\s*)?(?:{_TOMORROW}|{_PART_OF_DAY}\s*{_HOUR}|(?:再?过|等)\s*(?:\d+|半|[一二三四五六七八九十两几])\s*个?半?(?:小时|钟头|分钟|天)|{_HOUR}(?<=[钟半整])))"          # "三点，" may begin a list
_CLOCK = r"(?:(?:at|after|by|around) )?(?:\d{1,2}(?::\d\d|点\d\d)?(?: ?[ap]\.?m\.?)?|midnight|noon|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)(?: o['’]?clock)?)(?: (?:sharp|tonight|tomorrow))?"
_SOME_DAY = r"(?:tonight|tomorrow(?: (?:morning|noon|afternoon|evening|night))?|later(?: (?:today|tonight|on|this week))?|in (?:\d+|an?|two|three|a few|a couple of|half an) (?:minutes?|hours?|days?)|(?:on |next )(?:mon|tues|wednes|thurs|fri|satur|sun)day(?: (?:morning|afternoon|evening|night))?|next week)"
_AT = rf"(?:{_SOME_DAY}(?: {_CLOCK})?|(?:at|after) (?:{_CLOCK})(?: {_SOME_DAY})?)"
_LATER = _rx(rf"{_SO}{_DAY}(?:的时候\s*)?(?:再|才|来)?\s*(?:(?:开始|动手|开工)(?:做|干|弄|搞|写|改)?|(?:做|干|弄|搞)){_E}", rf"{_S}(?:only )?(?:start|begin|do)(?: (?:it|this|on it|with it|work|working))? {_AT}{_E}", rf"{_S}(?:wait|hold off) (?:until|till) (?:{_AT}|{_CLOCK}){_E}")
# at the very beginning: a time alone ("Tonight at twelve, add a footer"), or with the task right behind it ("明天再把首页改一下")
_LATER_ALONE = _rx(rf"{_SO}{_SURELY}{_DAY}{_E}", rf"{_S}{_AT}{_E}")
_PAST, _TELLS = re.compile(r"\s*(?:on|at|after) ", re.I), re.compile(r"\s*(?:the|an?|it|this|that|there|we|i|you|they|our|my|some|all|every)\b", re.I)     # "On Monday, the report was empty"
_LATER_FIRST = _rx(rf"{_SO}{_DAY}再(?:帮我|给我|开始|去|来)?", rf"{_SO}{_SURELY}{_DAY}(?:帮我|替我)?(?=[把给])",
                   rf"{_S}{_AT} (?=(?:add|fix|make|change|write|build|remove|update|refactor|create|translate|rename|clean|implement|move|delete)\b)")
_GO_ON = _rx(rf"{_S}(?:接着|继续)(?:做|干|弄|搞|写|改)?完?\s*(?:(?:昨[天晚]|前天|今天|早上|上午|下午|刚才|刚刚|上[次回]|之前|先前|上一?[个件]|没(?:做|干|弄|写)完)(?:做|干|弄|写)?的?\s*){{0,3}}[那这]?一?[个件些]?\s*(?:活儿?|事情?|任务|工作)?(?:做|干|弄|搞)?(?:下去|完)?{_E}",
             rf"{_S}(?:continue|carry on|go on|keep going|resume|pick up)(?: (?:with|on))?(?: (?:the|that|my|this))?(?: (?:last|previous|unfinished|yesterday['’]?s))?(?: (?:job|task|work|one))?(?: from)?(?: (?:yesterday|earlier|before|last (?:time|night)|where (?:we|you|i) left off))?{_E}")
_ALL = r"(?:整个|全部|所有|全)的?"
_PLACE = r"(?:项目|仓库|文件夹|目录|代码库?|文件|东西)"
_DELETE = r"(?:删|清[空掉]|抹掉|格式化)"
_THE_ALL = r"(?:project|repo(?:sitory)?|folder|directory|codebase|code ?base)"
_INSIDE = r"(?:里面?的?(?:所有|全部|一切)?的?(?:东西|文件|内容|代码))?"
_GONE = rf"{_DELETE}[掉除了光空]{{0,2}}"
_FROM = r"(?:都|全|给我|统统|通通|一起|彻底|\s){0,4}"
_VERBS = r"\b(?:delete|remove|wipe|erase|destroy|nuke)(?: out)?"
# the project as a whole, whatever is said behind it ("with everything in it"); and all files, unless only some are meant ("in dist")
_WIPE_IT = _rx(rf"整个\s*{_PLACE}{_INSIDE}\s*{_FROM}{_GONE}", rf"{_GONE}\s*(?:这个|我的|当前)?\s*整个\s*{_PLACE}{_INSIDE}",
               rf"(?:把)?(?:这个|我的|当前)?(?:项目|仓库)\s*(?:都|全|给我|\s){{0,3}}删[掉除了]{{0,2}}(?={_E}$)",
               rf"{_VERBS} (?:(?:the|this|my|our) )?(?:whole|entire) {_THE_ALL}", rf"{_VERBS} (?:(?:the|this|my|our) )?{_THE_ALL}(?={_E}$)",
               rf"{_VERBS} (?:everything|all (?:of )?(?:(?:the|my|our) )?(?:files|code)) (?:in|from|inside) (?:(?:the|this|my|our) )?(?:(?:whole|entire) )?{_THE_ALL}")
_WIPE_ALL = _rx(rf"{_ALL}\s*{_PLACE}{_INSIDE}\s*{_FROM}{_GONE}", rf"{_GONE}\s*(?:这个|我的|当前)?\s*{_ALL}\s*{_PLACE}{_INSIDE}",
                rf"把\s*(?:代码|项目|文件)\s*(?:都|全|给我){{1,3}}\s*{_DELETE}", rf"{_VERBS} (?:everything|all (?:of )?(?:(?:the|my|our) )?(?:files|code))")
_RM = re.compile(r"\brm\s+(?:-\S+\s+)*-[a-z]*r[a-z]*\s+(?:-\S+\s+)*(?:/\*?|~(?:/\*?)?|\.{1,2}(?:/\*?)?|\*)(?=[\s，。；]|$)", re.I)
_NOT_NOW = re.compile(r"(?:别|不要|不用|勿|防止|避免|误|don['’]?t|do not|never|not)\s*(?:把|给我|\s)*$", re.I)              # "别把整个项目删掉"
_A_PIECE = r"['’]s\b|\s*(?:的(?!话)|时|前|之前|按钮|功能|接口|选项|命令|button|endpoint|feature|option|command)"
_OF_SOMETHING = re.compile(rf"{_A_PIECE}|[里中上内]|\s*(?:in|from|of|under|on|about|that|which|with|without|related|except|but|matching|named|older|newer|larger|smaller)\b", re.I)     # "删掉整个项目的按钮"
_OF_IT = re.compile(rf"{_A_PIECE}|[里中上内](?!面?的?(?:所有|全部|一切))", re.I)
_TELL = re.compile(r"\s*先(?:说说|讲讲|说一?下).{0,12}?(?:打算|想法|思路|计划|方案|怎么|如何)")     # with something behind it, at the very beginning
_WHO = re.compile(r"\s*(?:分工|人员|人手|安排)\s*")                              # "分工：Codex 写，Claude 审"
_THANKS = re.compile(r"(?:(?:谢谢|多谢|辛苦|拜托)(?:你|了|啦)*|thanks|thank you|thx|please|[\s，,。.！!])*", re.I)
_CODE = re.compile(r"代码|改动|\b(?:the code|changes?|everything)\b", re.I)

_STOP = re.compile(r"[，。,;；！!？?\n:：]+|\.(?=\s|$)")
_ENDS = re.compile(r"[。！!？?\n.]")
_WHEN = re.compile(r"\b(?:when(?:ever)?|if|once|after|before|every|each|unless|while|until)\b|当(?![前天地作成])|如果|要是|万一|每(?:次|当|天|晚|周|个?月|小时)|一旦|只要|点一下|的时候|[时后]\s*$", re.I)      # what follows happens later, not now
_QUOTED = re.compile(r"「[^」\n]{1,300}」|『[^』\n]{1,300}』|“[^”\n]{1,300}”|\"[^\"\n]{1,300}\"|`[^`\n]{1,300}`|《[^》\n]{1,300}》|```.*?```", re.S)
_ITEM = re.compile(r"\s*(?:\d+\s*[.、)）]|[-*•])")                           # a line of a list
_LONGEST = 80                # an order is short; a longer clause is not looked at as one


class _Heard:
    def __init__(self, text: str):
        self.text, self.cuts, self.unreviewed, self.orders = text, [], [], {}
        self.only = False                    # nobody but the one who does it (and who is named to review) takes part
        self.does, self.reviews, self.barred, self.not_do, self.asks, self.reads, self.in_task, self.passed = [], [], [], [], [], None, False, False
        # the same length, without what stands in quotes; a name alone in quotes is still a name
        self.plain = _QUOTED.sub(lambda m: m[0] if _NAME.fullmatch(m[0][1:-1].strip()) else "□" * len(m[0]), text)
        for m in re.finditer("/", self.plain):                           # "Claude/Codex"
            i = m.start()
            if _BEHIND_SLASH.match(self.plain, i + 1) and _BEFORE_SLASH.search(self.plain[max(0, i - 40):i]):
                self.plain = self.plain[:i] + "、" + self.plain[i + 1:]
        self.first, self.tasks, self.later, self.listing, self.rest, self.changed = True, 0, False, False, 0, False
        at, parts = 0, []                                    # where this sentence says what is to be done
        for m in [*_STOP.finditer(self.plain), None]:
            b, end = (m.start(), m.end()) if m else (len(text), len(text))
            if self.plain[at:b].strip() and not self.clause(at, b, end):
                self.first, self.tasks, self.rest = False, self.tasks + 1, self.rest + 1
                self.later = self.later or bool(_WHEN.search(self.plain[at:b]))
                self.listing = self.listing or bool(m and m[0].strip()[-1:] in (":", "："))
                if not _THANKS.fullmatch(self.plain[at:b]):
                    parts.append(at)
            if not m or _ENDS.search(m[0]):              # "new users post, no review, it goes out at once": perhaps what is to be built
                sure = [(a, e) for a, e in self.unreviewed if not (parts and parts[0] < a < parts[-1] or _ITEM.match(text, text.rfind("\n", 0, a) + 1))]
                if len(sure) < len(self.unreviewed):
                    self.asks.append({"about": "no_review", "agents": []})
                    if not sure:
                        self.orders.pop("no_review", None)
                self.unreviewed, parts = sure, []
            if m and _ENDS.search(m[0]):
                self.tasks, self.later, self.listing = 0, False, False
            at = end
        if self.reads and (self.rest > 1 or self.cuts or re.search(r"[一-鿿] [一-鿿]", self.plain)):                              # "have Claude check the result, fix the footer": that may be the review
            self.does.remove(self.reads[:2])
            self.unclear([self.reads])
        if self.changed and (roles := [*self.does, *self.reviews]):
            self.unclear(roles)
            self.asks[-1]["about"] = "changed"
        whole = [m.span() for m in _NAME.finditer(self.plain)]
        self.in_task = self.in_task or any(not any(a <= m.start() < b for a, b in whole) for m in _TRACE.finditer(self.plain))

    def unclear(self, names: list, **more) -> None:
        models = {}
        for agent, model, *_ in names:
            if model and model not in models.setdefault(agent, []):
                models[agent].append(model)
        self.asks.append({"about": "unclear", "agents": list(dict.fromkeys(n[0] for n in names)), **({"models": models} if models else {}), **more})

    def clause(self, a: int, b: int, end: int) -> bool:
        """Note what the clause says. True when it is nothing but an order. One that names an AI is no part of the task."""
        names = []
        for m in _NAME.finditer(self.plain, a, b):
            agent = next(k for k in ("other", *NAMES) if m[f"is_{k}"])
            model = next((re.sub(r"(?<=[a-z]{2})[\s-]*(?=\d)|[\s-]+", "-", v.lower().removeprefix("chat").rstrip("-. ")) for k, v in m.groupdict().items() if v and not k.startswith("is_")), None)
            names.append(("" if agent == "other" else agent, model, m[0], m.start() - a, m.end() - a))
        flat, at = "", 0
        for *_, i, j in names:
            flat, at = flat + self.plain[a:b][at:i] + "\0", j
        flat = re.sub(r"[ \t]+", " ", (flat + self.plain[a:b][at:]).translate({ord(c): None for c in "「」『』“”\"`《》"})).strip()
        now = not self.later and not self.listing                       # "whenever it fails, …" and "three buttons: …" are the task
        listed = bool(_WHO.fullmatch(flat)) and self.plain[b:end].strip()[:1] in (":", "：")
        if not names:
            self.changed = self.changed or bool(_CHANGED.search(flat))
            if len(flat) <= _LONGEST and (key := self.nameless(flat, now)):
                if key == "no_review":
                    self.unreviewed.append((a, end))
                return True
        if listed or names and now and len(flat) <= _LONGEST and self.order(flat, names):
            if self.passed:
                self.passed, self.in_task = False, True
                return False
            self.cuts.append((a, end))
            return True
        lead = now and self.first and names and _LEAD.fullmatch(flat[:400]) and not _WHEN.search(flat)
        if lead:
            self.add(self.does, names[0], "do")
            self.only = self.only or bool(re.match(rf"{_S}只用", flat))
            self.reads = names[0] if names[0][0] and _READS.search(flat) else None
        if self.first and _TELL.match(flat):
            self.orders["tell_first"] = True
        self.others(flat, names, 1 if lead else 0)
        return False

    def nameless(self, flat: str, now: bool) -> str | None:
        """The order the clause is, by its key; None when it is none, or not one for now."""
        mark = _ITEM.match(flat)
        for key, value, rule in _ORDERS:
            item = key == "no_review" and mark and rule.fullmatch(flat[mark.end():].strip())            # "- no review", a line of the list
            if not item and not rule.fullmatch(flat):
                continue
            if key == "no_review" and (item or not now or self.tasks > 1):       # "buttons Approve, Reject, Skip review"
                self.asks.append({"about": "no_review", "agents": []})
                return None
            if now:
                self.orders.setdefault(key, value)
            return key if now else None
        return None

    def order(self, flat: str, names: list) -> bool:
        """The whole clause is one order, or several in a row ("Codex 写 Claude 审")."""
        one = _PAIR.sub("", flat)
        if len(names) > 1 and one.count("\0") == 1 and all(n[0] for n in names):     # "neither Claude nor Codex"
            kind = next((k for k, rule in (("not_do", _BAN_DO), ("barred", _BAN)) if rule.fullmatch(one)), None)
            if kind and not any(n[1] for n in names):
                getattr(self, kind).extend(n[0] for n in names)
                return True
        if len(names) == 1 and names[0][0] and _ONLY.fullmatch(flat):
            self.add(self.does, names[0], "do")
            self.only = True
            return True
        found, at = [], 0
        for i in range(len(names)):
            begin = flat.index("\0", at)
            stop = flat.index("\0", begin + 1) if i + 1 < len(names) else len(flat)
            # the words before the next name may belong to it: "Codex 写 让 Claude 审"
            for cut in ([stop] if i + 1 == len(names) else range(stop, begin, -1)):
                rest = flat[cut:]
                kind = next((k for k, rule in (("not_review", _NOT_REVIEW), ("not_do", _BAN_DO), ("barred", _BAN), ("reviews", _REVIEW), ("does", _DO)) if rule.fullmatch(flat[at:cut].strip())), None)
                if kind and (i + 1 == len(names) or any(r.fullmatch(rest[:self._next(rest)].strip()) for r in (_REVIEW, _DO, _BAN, _BAN_DO, _NOT_REVIEW))):
                    found.append(kind)
                    at = cut
                    break
            else:
                return False
        if any(kind in ("not_do", "barred") and name[1] for kind, name in zip(found, names)):        # "not Opus" does not rule out all of Claude
            return False
        for kind, name in zip(found, names):
            if kind == "not_review":
                self.asks.append({"about": "unclear", "agents": [name[0]], "part": "review"} if name[0] else {"about": "unknown", "agents": [name[2]], "part": "review"})
            elif kind in ("does", "reviews"):
                self.add(getattr(self, kind), name, "do" if kind == "does" else "review")
            elif name[0]:
                getattr(self, kind).append(name[0])
            else:                                                        # "not Kimi": ccx has none; said, not dropped
                self.passed = True
        return True

    @staticmethod
    def _next(rest: str) -> int:
        """Where the first order of `rest` may end: before the second name in it (its lead-in words go with the later one)."""
        one = rest.find("\0")
        two = rest.find("\0", one + 1)
        return len(rest) if two < 0 else two

    def add(self, to: list, name: tuple, part: str) -> None:
        if name[0]:
            to.append((name[0], name[1]))
        else:
            self.asks.append({"about": "unknown", "agents": [name[2]], "part": part})

    def others(self, flat: str, names: list, skip: int) -> None:
        """Names in the middle of something else: each is asked about, two that belong together at once."""
        at, together, lost = -1, [], []
        for i, (agent, model, word, *_) in enumerate(names):
            at = flat.index("\0", at + 1)
            pair = _PAIR.match(flat, at)
            before = flat[max(0, at - 30):at]
            meant = _MEANT.search(before) or _THEIRS.fullmatch(flat, at)
            topic = not pair and not together and (_TOPIC.match(flat, at + 1) or _A_WORD.fullmatch(word))
            poem = _POEM.fullmatch(word) and _A_POEM.search(before)
            if i < skip or poem or (topic and not meant):
                self.in_task = self.in_task or bool(i >= skip and (poem or not _A_WORD.fullmatch(word)))
                together = []
                continue
            together.append((agent, model, word))
            if pair:
                continue
            lost += [w[2] for w in together if not w[0]]
            if known := [w for w in together if w[0]]:
                self.unclear(known)
            together = []
        if lost:
            self.asks.append({"about": "unknown", "agents": list(dict.fromkeys(lost)), "part": "do"})

    def task(self) -> str:
        """The person's own text without the clauses in `cuts`."""
        if not self.rest:
            return ""
        out, at = [], 0
        for a, b in self.cuts:
            out.append(self.text[at:a])
            at = b
        whole = "".join([*out, self.text[at:]]).strip()
        if self.cuts and _THANKS.fullmatch(whole):
            return ""
        return re.sub(r"[\s，,、;；:：]+$", "", whole) if self.cuts and at >= len(self.text) else whole


def _clauses(text: str) -> tuple[str, list[tuple[int, int, int]]]:
    """The text without what stands in quotes (the same length), and its clauses: begin, end, and end with what separates it."""
    plain, at, out = re.sub(r"(?<=\d)[:：](?=\d\d)", "点", _QUOTED.sub(lambda m: "□" * len(m[0]), text)), 0, []        # "23:30" is one word
    for m in [*_STOP.finditer(plain), None]:
        b, end = m.span() if m else (len(text), len(text))
        if plain[at:b].strip():
            out.append((at, b, end))
        at = end
    return plain, out


def _parts(text: str) -> list[dict]:
    """A job that is to be divided, with what each is to do ("分工做：Codex 写导出，Claude 写说明"), as jobs of their own: {what, who, text},
    `text` being the sentence that asks for that one alone. What stands before them goes with each, what follows one with that
    one. Empty: it is not to be divided, or it is not said how."""
    plain, clauses = _clauses(text)
    ways = [next((rule for rule in (_DIVIDE, _DIVIDE_IT) if b - a <= _LONGEST and rule.fullmatch(plain[a:b])), None) for a, b, _ in clauses]
    if len(clauses) < 2 or not any(ways):
        return []
    last = len(clauses) - 1                                 # the last clause that is work; behind it, what is said holds for all
    while last and (_THANKS.fullmatch(said := plain[slice(*clauses[last][:2])].strip()) or _LATER.fullmatch(said[:_LONGEST]) or _order_of(said)):
        last -= 1
    zh, before, all_, parts, verb = bool(re.search(r"[一-鿿]", text)), [], [], [], "do"
    reviewed = False                                        # one part has a reviewer of its own
    for at, (a, b, _) in enumerate(clauses):
        if ways[at]:
            continue
        names = list(_NAME.finditer(plain, a, b))
        for i, j in zip([a, *(m.start() for m in names[1:])], [*(m.start() for m in names[1:]), b]):      # "Codex 写后端 Claude 写页面"
            said, name = text[i:j].strip(), next((m for m in names if i <= m.start() < j), None)
            flat = plain[i:j] if not name else plain[i:name.start()] + "\0" + plain[name.end():j]
            m = _PART.fullmatch(flat) if j - i <= 400 else None
            if m and (name is None or "\0" in m[0][:m.start(next(k for k in ("zh", "act", "np") if m[k]))]):
                n = len(flat) - m.start(next(k for k in ("zh", "en", "np") if m[k]))           # counted from the end: the name before it is flattened
                what = text[j - n:j].strip()
                verb = _ACTS[m["act"].lower()] if m["act"] else verb                             # "Codex writes the export, Claude the docs"
                parts.append({"what": [what if m["zh"] else f"{verb} {what}"], "who": text[name.start():name.end()] if name else None})
            elif not said:
                continue
            elif re.match(r"(?:两[边家个]|他们|大家)?(?:都|全都|全部)|(?:both|all)\b", said) or _LATER.fullmatch(plain[i:j][:_LONGEST]) or (kind := _order_of(said)) == "all" or kind == "review" and (not parts or at >= last and not reviewed):
                all_.append(said)                                                                # for each of them
            else:
                reviewed = reviewed or kind == "review"
                (parts[-1]["what"] if parts else before).append(said)
    if len(parts) < 2 or len(parts) > 4 or len({p["who"] for p in parts if p["who"]}) not in (0, len(parts)) or not parts[0]["who"] and _DIVIDE not in ways:
        return []
    sep = "，" if zh else ". "
    for p in parts:
        p["text"] = sep.join([*all_, *before, *p["what"], *([f"{p['who']} 写" if zh else f"{p['who']} does it"] if p["who"] else [])])
        p["what"] = sep.join(p["what"])
    parts[0]["shared"] = all_
    return parts


def _order_of(said: str) -> str:
    """What a clause of a divided job is besides work: "all" (an order for every part: "no review", "not Gemini"), "review"
    (somebody is to review), or "" (a part of the work)."""
    got = _hear(said) if len(said) <= _LONGEST else {"wish": {"task": said}}
    if "task" in got["wish"] or "to" in got["wish"] or len(got["asks"]) == 1 and not got["wish"]:
        return ""
    return "review" if "reviewer" in got["wish"] else "all"


def _go_on(text: str) -> str | None:
    """It asks to go on with a job that is there ("继续昨天那个活"): what else is said, perhaps nothing. None: it does not."""
    plain, clauses = _clauses(text)
    if clauses and clauses[0][1] <= _LONGEST and _GO_ON.fullmatch(plain[clauses[0][0]:clauses[0][1]]):
        rest = text[clauses[0][2]:].strip()
        return "" if _THANKS.fullmatch(rest) else rest
    return None


def _without_later(text: str) -> str | None:
    """The text without "今晚十二点再开始做". None: no time was said."""
    plain, clauses = _clauses(text)
    cuts = [(a, end) for a, b, end in clauses if b - a <= _LONGEST and _LATER.fullmatch(plain[a:b])]
    if not cuts and len(clauses) > 1 and clauses[0][1] <= _LONGEST and _LATER_ALONE.fullmatch(plain[clauses[0][0]:clauses[0][1]]) and not (
            re.match(rf"\s*{_TOMORROW}", plain[clauses[1][0]:clauses[1][1]]) and re.fullmatch(rf"{_SO}{_TOMORROW}\s*", plain[clauses[0][0]:clauses[0][1]].rstrip("，,、 ")) or _PAST.match(plain, clauses[0][0]) and _TELLS.match(plain, clauses[1][0])):
        cuts = [(0, clauses[len(clauses) > 2 and bool(_LATER_ALONE.fullmatch(plain[clauses[1][0]:clauses[1][1]][:_LONGEST]))][2])]          # "明天，下午三点，把…"
    if not cuts and clauses and (m := _LATER_FIRST.match(plain[clauses[0][0]:clauses[0][1]][:_LONGEST])) and m.end() < clauses[0][1]:
        cuts = [(0, clauses[0][0] + m.end())]
    out, at = "", 0
    for a, b in cuts:
        out, at = out + text[at:a], b
    return re.sub(r"[\s，,、;；:：]+$", "", out + text[at:]).strip() if cuts else None


def _wipes(text: str) -> bool:
    """All of a project is to be deleted."""
    plain, clauses = _clauses(text)
    return bool(_RM.search(text)) or any(not _NOT_NOW.search(plain[max(0, m.start() - 12):m.start()]) and not other.match(plain, m.end())
                                      for a, b, _ in clauses for rule, other in ((_WIPE_IT, _OF_IT), (_WIPE_ALL, _OF_SOMETHING)) for m in rule.finditer(plain, a, b))


def hear(text: str) -> dict:
    """What `_hear` hears, and before it what no job can be made of without a word from the person. More of `asks`, each before
    those of `_hear`:
      wipe      all of a project is to be deleted
      parts     it is to be divided, and ccx cannot do that yet: `parts` [{what, who, text}] can be asked for one by one
      which     to go on with a job that is there; `rest`: what else was said
      later     it is to begin at some other time, and ccx has no clock for that; `whole`: the task with those words"""
    text = (text or "").strip()
    now, parts, rest = _without_later(text), _parts(text), _go_on(text)
    if parts:                                                # kept whole, it is one job, and what was said for every part counts
        got = _hear("，".join([*parts[0].pop("shared"), "□"]))
        got = {**got, "wish": {**got["wish"], "task": text if now is None else now, "split": True}, **({"in_task": True} if parts[0]["who"] else {})}
    else:
        got = _hear(text if now is None else now)
    first = [{"about": "wipe", "agents": []}] if _wipes(text) else []
    if parts:
        first.append({"about": "parts", "agents": [], "parts": parts})
    elif rest is not None:
        first.append({"about": "which", "agents": [], "rest": rest})
    if now is not None:
        first.append({"about": "later", "agents": [], "whole": text if parts else _hear(text)["wish"].get("task", text)})
    return {**got, "asks": [*first, *got["asks"]]}


def _hear(text: str) -> dict:
    """{wish, asks}, in_task: True when a name was taken for a part of the task without asking, and only: True when nobody else is to take part. wish: what was said clearly, only the keys that were: task, to and reviewer ({agent, model}), no_review,
    not_these, split, pace, tell_first.
    asks: what to ask back before anything starts, in order: {about, agents}, and `models` ({agent: [model]}) that were named. about:
      unknown   ccx does not work with this one; `part` says for what: do | review
      both      named and ruled out at once
      several   these are all to do the work, and it is not split between them
      reviewer  several are to review
      unclear   this one was named (or these, together) and it is not clear for what; part "review": it is not to review, and
                nobody said who is to instead
      changed   these were to do it or to review, and then the person seems to take that back
      who       this one is only to review, not to do it; nobody said who does
      no_review "no review" was said where it may be a part of the task
      task      nothing was said about what is to be done"""
    h = _Heard(text)
    wish = dict(h.orders)
    # "Claude does it, best with Opus": one and the same
    does, reviews = ([n for n in dict.fromkeys(x) if n[1] or not any(m[0] == n[0] and m[1] for m in x)] for x in (h.does, h.reviews))
    doers, reviewers = (list(dict.fromkeys(a for a, _ in x)) for x in (does, reviews))

    def worker(named: tuple) -> dict:
        return {"agent": named[0], **({"model": named[1]} if named[1] else {})}

    def ask(about: str, named: list) -> dict:
        models = {a: [m for b, m in named if b == a and m] for a, _ in named}
        return {"about": about, "agents": list(models), **({"models": m} if (m := {a: x for a, x in models.items() if x}) else {})}
    clash = [n for n in does if n[0] in h.barred + h.not_do] + [n for n in reviews if n[0] in h.barred]
    does, reviews = ([n for n in x if n not in clash] for x in (does, reviews))
    if len(does) == 1:
        wish["to"] = worker(does[0])
    if len(reviews) == 1:
        wish["reviewer"] = worker(reviews[0])
    asks = []
    if reviews and wish.pop("no_review", None):
        asks.append({"about": "no_review", "agents": []})
    elif wish.get("no_review"):                            # settled, so whoever does the work is not told of it
        h.cuts = sorted([*h.cuts, *h.unreviewed])
    if out := [a for a in dict.fromkeys(h.barred + h.not_do) if a not in reviewers and a not in [n[0] for n in clash]]:
        wish["not_these"] = out
    task = h.task()
    if not task and not does and len(reviews) == 1 and _CODE.search(h.text):      # "have Claude review the changes": that is the task
        wish["to"], task = wish.pop("reviewer"), h.text
    if task:
        wish["task"] = task
    for a in h.asks:
        if a not in asks:
            asks.append(a)
    asks += [ask("both", clash)] * bool(clash) + [ask("several", does)] * (len(does) > 1) + [ask("reviewer", reviews)] * (len(reviews) > 1)
    if not does and (only := [a for a in dict.fromkeys(h.not_do) if a in reviewers]):
        asks.append({"about": "who", "agents": only})
    if not task:
        asks.append({"about": "task", "agents": []})
    return {"wish": wish, "asks": asks, **({"in_task": True} if h.in_task else {}), **({"only": True} if h.only and len(does) == 1 else {})}


def _settled(ask: dict, wish: dict, heard: dict) -> bool:
    """Does the wish answer it already, by what was clicked? What was `heard` in the same text does not answer it."""
    if ask["about"] in ("parts", "which", "wipe", "later"):
        return False
    doer, reviewer = (any(k in wish and wish[k] != heard.get(k) for k in keys) for keys in (("to",), ("reviewer", "no_review")))
    chosen = {w["agent"]: w.get("model") or "" for w in (wish.get("to"), wish.get("reviewer")) if w}
    if ask["about"] in ("both", "unclear", "changed") and not ask.get("part"):
        before = {w["agent"] for w in (heard.get("to"), heard.get("reviewer")) if w} | set(heard.get("not_these", []))
        return all(a not in before and (a in wish.get("not_these", []) or a in chosen and any(("-" + chosen[a]).endswith("-" + m) for m in ask.get("models", {}).get(a, [""])))
                   for a in ask["agents"])
    return {"several": doer, "who": doer, "unknown": reviewer if ask.get("part") == "review" else doer, "unclear": reviewer, "reviewer": reviewer, "no_review": reviewer,
            "task": bool(wish.get("task"))}[ask["about"]]


def understand(text: str, wish: dict | None = None, picked: str | None = None) -> dict:
    """{wish, ask} (and in_task and only, see `_hear`) of a sentence and what was clicked beside it, which wins. ask: None, or the first question left.
    A wish that holds the task is whole (it came from an earlier answer): the sentence is not heard again, only the questions
    behind the one that `picked` answers are asked. `picked` is the last word. An unknown one is a ValueError."""
    wish, left, got = dict(wish or {}), [], hear(text)
    fresh = picked or not wish.get("task")
    if picked:
        n, _, key = picked.partition("/")
        wish = pick(wish, key)
        if key == "as_said" and int(n) < len(got["asks"]) and (whole := got["asks"][int(n)].get("whole")):
            wish["task"] = whole
        left = list(enumerate(got["asks"]))[int(n) + 1:]
    elif not wish.get("task"):
        clicked, wish = wish, {**got["wish"], **wish}
        left = list(enumerate(got["asks"]))
        if "reviewer" in clicked:
            wish.pop("no_review", None)
        elif clicked.get("no_review"):
            wish.pop("reviewer", None)
        if out := [a for a in wish.get("not_these", []) if a in clicked.get("not_these", []) or a not in [(clicked.get(k) or {}).get("agent") for k in ("to", "reviewer")]]:
            wish["not_these"] = out
        else:
            wish.pop("not_these", None)
    ask = next(({**a, "n": str(n)} for n, a in left if not _settled(a, wish, got["wish"])), None)
    if not ask and not wish.get("task"):
        ask = {"about": "task", "agents": [], "n": str(len(got["asks"]))}
    return {"wish": wish, "ask": ask, **({"in_task": True} if got.get("in_task") else {}),
            **({"only": True} if got.get("only") and fresh and (wish.get("to") or {}).get("agent") == got["wish"]["to"]["agent"] else {})}


def choices(wish: dict, ask: dict, agents) -> list[str]:
    """What the person can answer to `ask`, each as the `picked` of the next `understand`. `agents`: the ones ccx can use,
    best first. After the number: do:NAME | review:NAME (both also NAME/MODEL) | not:NAME[,NAME] | as_said (none of it was an order) | any (ccx
    chooses) | no_review | now | sure | whole (not divided). Three are for the page itself, `understand` does not take them: part:N (that part
    alone is asked for), job:ID (it goes on), leave (nothing is done)."""
    named, about = ask["agents"], ask["about"]
    others = [a for a in agents if a not in named and a not in wish.get("not_these", [])]
    doer, reviewer = ((wish.get(k) or {}).get("agent") for k in ("to", "reviewer"))

    models = ask.get("models", {})

    def keys_for(what: str, names, but: str | None) -> list[str]:
        return [f"{what}:{a}" + (f"/{m}" if m else "") for a in names if a != but for m in models.get(a, [""])]

    def do(names):                                                     # also in place of the one there is
        return [k for k in keys_for("do", names, reviewer) if k != f"do:{doer}"]

    def review(names):
        return [k for k in keys_for("review", names, doer) if k != f"review:{reviewer}"]
    no = ["not:" + a for a in named] + ["not:" + ",".join(named)] * (len(named) > 1) + ["no_review"] * (reviewer in named)
    keys = {"several": lambda: [*(do(named) or do(others)), "any"],
            "unclear": lambda: [*review(others), "no_review"] if ask.get("part") else [*(review(named) + do(named) if doer and not reviewer else do(named) + review(named)), *no, "as_said"],
            "changed": lambda: [*no, "as_said"],
            "no_review": lambda: ["no_review", "as_said"],
            "reviewer": lambda: review(named) or [*review(others), "no_review"],
            "same": lambda: [*review(others), "no_review"],
            "who": lambda: do(others) or do([a for a in agents if a not in named]),
            "nobody": lambda: do(agents),
            "parts": lambda: [*(f"part:{i}" for i in range(len(ask["parts"]))), "whole"],
            "which": lambda: ["as_said"], "wipe": lambda: ["leave", "sure", "as_said"], "later": lambda: ["now", "leave", "as_said"],
            "unknown": lambda: [*review(others), "any" if reviewer else "no_review"] if ask.get("part") == "review" else [*do(others), "any"],
            "both": lambda: [*do(named), *review(named), *no]}.get(about, list)()
    return [f"{ask['n']}/{k}" for k in keys]


def pick(wish: dict, key: str) -> dict:
    """The wish with one answer to a question put in."""
    what, _, who = key.partition(":")
    agent, slash, model = who.partition("/")
    known = re.compile(r"[a-z][a-z0-9_-]{0,39}").fullmatch               # whether there is such an AI is for ccx to say
    if what == "not" and (out := who.split(",")) and all(map(known, out)):
        wish = {k: v for k, v in wish.items() if k not in ("to", "reviewer") or v.get("agent") not in out}
        return {**wish, "not_these": [*[a for a in wish.get("not_these", []) if a not in out], *out]}
    if what in ("do", "review") and known(agent) and bool(slash) == bool(re.fullmatch(r"[\w.-]{1,40}", model)):
        left = [a for a in wish.get("not_these", []) if a != agent]
        wish = {**{k: v for k, v in wish.items() if k != "not_these"}, **({"not_these": left} if left else {})}
        if what == "do":
            return {**wish, "to": {"agent": agent, **({"model": model} if model else {})}}
        return {**{k: v for k, v in wish.items() if k != "no_review"}, "reviewer": {"agent": agent, **({"model": model} if model else {})}}
    if key == "no_review":
        return {**{k: v for k, v in wish.items() if k != "reviewer"}, "no_review": True}
    if key in ("as_said", "any", "now", "sure", "whole"):
        return dict(wish)
    raise ValueError(key)


def _w(zh: str, en: str) -> dict:
    return {"zh": zh, "en": en}


def question(wish: dict, ask: dict, agents, jobs=()) -> dict:
    """`ask` in words, with what can be answered: {ask, options: [{key, say}]}, each text as {"zh": ..., "en": ...}. Besides
    what `hear` asks: same (one is to do it and to review it), nobody (all are ruled out). `jobs`: [(id, words)] that can go on.
    An option with `text` is a sentence of its own: the page puts it in its box, and keeps those in `then` for afterwards. `who`: it names who does it."""
    about, part, named = ask["about"], ask.get("part"), ask["agents"]
    label = {a: a.capitalize() for a in (*NAMES, *agents)}
    zh, en = (sep.join(label.get(a, a) for a in named) for sep in ("、", ", "))
    words = {"several": _w(f"你说了 {zh}，让哪个做？", f"You named {en}. Who should do it?"),
             "unclear": _w(f"不要 {zh} 审。换谁审，还是不另请人审？", f"{en} is not to review. Who does, or no separate review?") if part == "review" else
             _w(f"你提到了 {zh}，要{'谁' if len(named) > 1 else '它'}做什么？", f"You mentioned {en}. What for?"),
             "reviewer": _w(f"你点了不止一个来审：{zh}。要哪个？", f"You named more than one reviewer: {en}. Which one?"),
             "same": _w(f"{zh} 不能审自己写的。换谁审？", f"{en} should not review its own work. Who reviews?"),
             "unknown": _w(f"{zh} 在这里用不上。换谁？", f"{en} cannot be used here. Who instead?"), "both": _w(f"{zh} 到底用不用？", f"Should {en} be used or not?"),
             "nobody": _w("你说哪家都不用。那让谁做？", "You ruled out every AI. Who should do it?"),
             "no_review": _w("「不用审」是说这件活不用审，还是活里的一句话？", "“No review”: is that for this job, or a part of the task?"),
             "changed": _w(f"你先点了 {zh}，后面像是又改口了。还用吗？", f"You named {en} and then seem to take it back. Still use?"),
             "who": _w(f"{zh} 只审不做。那谁来做？", f"{en} is only to review. Who does it, then?"),
             "parts": _w(f"ccx 还不会把一件活拆给几家同时做。可以当成 {len(ask.get('parts', []))} 件，一件一件派。先派哪件？", f"ccx cannot divide one job between several AIs yet. It can go out as {len(ask.get('parts', []))} jobs, one by one. Which first?"),
             "which": _w("接着做哪一件？", "Go on with which one?") if jobs else _w("没找到能接着做的活。", "There is no job here that can go on."),
             "wipe": _w("这句话是要删掉整个项目的东西。真的要删吗？", "This asks to delete everything in the project. Do you really want that?"),
             "later": _w("ccx 现在不会定时开工。马上做，还是先放着？", "ccx cannot start a job at a set time yet. Do it now, or leave it for now?"),
             "task": _w("听到了谁来做，还没听到要做什么。要做什么？", "I heard who, but not what. What needs doing?")}
    kept = about == "unknown" and wish.get("reviewer" if part == "review" else "to")

    def option(key: str) -> dict:
        what, _, agent = key.partition("/")[2].partition(":")
        if what == "part":
            part = ask["parts"][int(agent)]
            who = part["who"] and re.sub(r"^[a-z]", lambda m: m[0].upper(), part["who"])
            return {"key": key, "say": _w(f"先派：{part['what']}" + (f"（{who}）" if who else ""), f"First: {part['what']}" + (f" ({who})" if who else "")), "text": part["text"], "who": bool(who), "then": [p["text"] for p in ask["parts"] if p is not part]}
        agent, _, model = agent.partition("/")
        both = [label[a] for a in agent.split(",")] if "," in agent else []
        zh, en = ("、".join(both), " and ".join(both)) if both else [" ".join(x for x in (label.get(agent, ""), model) if x)] * 2
        return {"key": key, "say": {
            "do": _w(f"改让 {zh} 做", f"{en} does it instead") if wish.get("to") else _w(f"让 {zh} 做", f"{en} does it"),
            "review": _w(f"改让 {zh} 审", f"{en} reviews instead") if wish.get("reviewer") else _w(f"让 {zh} 审", f"{en} reviews"), "not": _w(f"不用 {zh}", f"Leave {en} out"),
            "whole": _w("不分，一家全做", "Keep it one job for one AI"), "now": _w("马上做", "Do it now"), "sure": _w("是，都删掉", "Yes, delete it all"),
            "leave": _w("不删，我再改改这句话", "No, let me change the words") if about == "wipe" else _w("先放着，字留在框里", "Leave it; the words stay in the box"),
            "as_said": _w("都不是，这是一件新活", "None of these: it is a new job") if about == "which" else _w("没改口，照先前说的", "Yes, as I said first") if about == "changed" else _w("只是活里的一句话", "It is only a part of the task"),
            "any": _w("就按现在的来", "Leave it as it is") if kept else _w("你帮我挑", "Choose for me"),
            "no_review": _w("不另请人审", "No separate review")}[what]}
    more = [{"key": f"{ask['n']}/job:{i}", "say": say, "text": ask.get("rest", "")} for i, say in jobs] if about == "which" else []
    return {"ask": words[about], "options": [*more, *(option(k) for k in choices(wish, ask, agents))]}
