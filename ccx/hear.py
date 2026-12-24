"""What a sentence asks for besides the task itself: who does it, who reviews, whom to leave out, split or not, fast or
cheap, "tell me first". Fixed rules, no model call; text in, a `wish` out (the shared interface's word for it).

Only a few set phrases are orders, and only where a clause begins with them (or is nothing else). A name anywhere else
either plainly belongs to the task ("the Codex log", "what Codex wrote") or is asked about. The task keeps the person's own
text: only the words of an order are cut out of it."""
from __future__ import annotations

import re

# what people call them; a model word names its company too
NAMES = {
    "claude": r"claude(?:\s*code)?(?:\s*的?\s*(?P<claude>opus|sonnet|haiku|fable))?|(?P<claude2>opus|sonnet|haiku|fable)|克劳德",
    "codex": r"codex|gpt(?:-?[\d.]+)?(?:-\w+)?",
    "antigravity": r"(?:google\s*)?antigravity|gemini(?:\s*(?P<antigravity>pro|flash))?|反重力",
}
OTHERS = r"kimi|qwen|千问|通义|copilot|grok|deep\s?seek|豆包|智谱|glm(?:-?[\d.]+)?|cursor"
_NAME = re.compile(r"(?<![A-Za-z0-9_./\\-])(?:" + "|".join(f"(?P<is_{a}>{p})" for a, p in {**NAMES, "other": OTHERS}.items()) + r")(?![A-Za-z0-9_/\\-]|\.[A-Za-z])", re.I)
_ALSO_A_WORD = re.compile(r"opus|sonnet|haiku|fable|cursor", re.I)            # "write a haiku" names nobody


def _rx(pattern: str) -> re.Pattern:
    """`@` stands for a name (put in place of every name before matching)."""
    return re.compile(pattern.replace("@", "\0"), re.I)


# what people say on the way to the point, and after it
_S = (r"(?:嗯|呃|啊|那个|那|这个|这件事?|这活|这块|这次|你|咱们?|我们?|我想|我要|想|要|麻烦|帮我|帮忙|给我|先|再|也|还是|可以|能不能|可不可以|最后|到时候|顺便|直接|干脆|"
      r"[写做改修干弄](?:完|好)|完了|以后|后|了|然后|接着|之后|"
      r"so|um|uh|well|ok(?:ay)?|hey|hi|please|pls|just|maybe|also|finally|and|then|but|can|could|would|will|you|i|we|want|need|like|to|this time|for this(?: one)?|(?:after|after)wards?|"
      r"i'd|\s){0,16}")
_E = r"(?:了|吧|呗|哈|啊|就行|就好|即可|please|pls|this time|again|\s){0,8}"
_HELP = r"(?:你|来|去|帮我|帮忙|负责|动手|再|先|最后|到时候|后面|顺便|给我|一起|也|直接|to|can|should|will|please|also|then|\s){0,12}"
_IT = r"(?:(?:一下|一眼|一遍|它|这个|这些|代码|改动|结果|看|有没有问题|有问题没|it|this|that|the code|the change|the result|everything|over|after(?:wards)?|at the end|on (?:this|it)|\s){0,12})" + _E
_MAKE = r"(?:让|叫|请|由|找|let|have|get|ask|want)\s*@"
_HAND = r"(?:(?:交给|派给|换成?|(?:就)?用|使用|use|(?:give|hand) (?:it|this) to)\s*@)"
_WORK = r"(?:写|做|改|修|弄|搞|干|实现|处理|开发|完成|来|上)"
_WORKS = r"(?:writes?|does|do|builds?|fix(?:es)?|implements?|codes?|makes?|handles?|takes? (?:it|this|care of (?:it|this)))\b"
_REVIEW = r"(?:做)?(?:审(?!查功能|批|计)查?核?|复审|复核|把关|验收|挑错|挑毛病|检查|过一遍|过一下|过目|reviews?\b|(?:double[- ]?)?checks?\b)"
_LOOK = r"(?:看看?|瞧瞧?|瞅瞅?|盯|瞄|looks? (?:at|over)\b|looks?\b|takes? a look(?: at)?)"
_NO = r"(?:不要|不想|别|甭|不用|don['’]?t|do not|never|rather not|not)\s*(?:再|又|继续|want(?: to)?|again|ever|\s)*"
_BADLY = _rx(r"慢|报错|乱码|失败|出错|不了|不动|老是|总是|的时候|会|\b(?:fails?|errors?|crash\w*|slow(?:ly)?|when)\b")
_AFTER_PAST = r"(?:了|过|完|好|出|得|不|的|动(?!手)|法|成|版)"

# "A clause that begins so". Groups: rest = what is left for the task.
_DO_FREE = [_rx(p) for p in (                                          # the first thing said: whatever follows is the task
    rf"{_S}{_MAKE}{_HELP}(?:on (?:this|it)\s*[:：,]?\s*)?(?P<rest>.*)", rf"{_S}{_HAND}\s*(?:来|去|帮我|to\b|for (?:this|it)\s*[:：,]?|\s)*(?P<rest>.*)",
    rf"{_S}@{_HELP}(?P<rest>{_WORK}(?!{_AFTER_PAST}).*)", rf"{_S}@\s+(?:should|please|to)\s+(?P<rest>{_WORKS}.*)", rf"@\s*[:：]\s*(?P<rest>.+)")]
_DO_ONLY = [_rx(p) for p in (                                          # and later on: only who, and nothing about what
    rf"{_S}{_MAKE}{_HELP}(?:{_WORK}|{_WORKS})?{_IT}", rf"{_S}{_HAND}{_HELP}(?:{_WORK}|{_WORKS})?{_IT}", rf"{_S}@{_HELP}(?:{_WORK}|{_WORKS}){_IT}",
    rf"{_S}(?:do|build|make|fix|write|implement|handle) (?:it|this|that) with @{_E}")]
_DO_END = _rx(rf"(?P<rest>.+?)\s*(?:让|由|交给|派给)\s*@{_HELP}{_WORK}?{_E}")       # "支付这块让 Codex 干"
_NOT_END = _rx(r"就|时|会|每|自动|如果|按钮|当|能|可以|别|不")
_REVIEWS = [_rx(p) for p in (
    rf"{_S}(?:{_MAKE}|(?:交给|给|用|use)\s*@|@){_HELP}(?P<rest>{_REVIEW}.*)", rf"{_S}(?:review(?:ed)?|checked?) (?:it )?(?:by|with) @{_E}",
    rf"{_S}(?:审查?|检查|复核)(?:的?人)?(?:就?用|给|交给|找|让|由|换成?|是)\s*@{_E}", rf"{_S}@ (?:as|is) (?:the )?reviewer{_E}")]
_LOOKS = _rx(rf"{_S}(?:{_MAKE}|(?:交给|给|用)\s*@){_HELP}(?P<rest>{_LOOK}.*)")
_NOT = [_rx(p) for p in (
    rf"{_S}{_NO}(?:让|用|叫|给|找|派给|交给|使用|let|use|have|ask|get|using|give (?:it|this) to)?\s*@\s*(?:来|去|to)?\s*(?:(?:碰|动|管|参与|touch).*|(?:{_WORK}|{_WORKS})?{_IT}|(?:for|on) (?:this|it){_E})",
    rf"{_S}@\s*(?:就|先|这次|也)*(?:别|不要|不用|算了)(?:来|写|做|碰|动|管|参与|插手)?{_E}", rf"{_S}除了\s*@\s*(?:以外|之外)?[,，]?\s*(?:谁|哪个|哪家|别的|其他)?都(?:行|可以|能){_E}",
    rf"{_S}(?:without|except(?: for)?) @{_E}")]
_NOT_REVIEW = _rx(rf"{_S}{_NO}(?:让|叫|给|找|要|let|have|ask|get)?\s*@{_HELP}{_REVIEW}{_IT}")
_BUT = _rx(rf"{_S}(?:use |let |have |ask |get )?(?:anyone|anybody|any (?:ai|agent)|any(?:thing)?) (?:but|except) @\s*(?:to\b)?\s*(?P<rest>.*)")
_SWAP = _rx(rf"{_S}把\s*@\s*(?:换成|换为)\s*@\s*来(?P<rest>.*)")
_TOPIC = _rx(r"\s*(?:的(?!话)|['’]s\b|api\b|sdk\b|cli\b|mcp\b|接口|适配器|插件|模型|日志|文档|命令|设置|配置|额度|账号|对话|会话|记录|登录|支持|集成|别名|"
             r"adapters?\b|plugins?\b|logs?\b|docs?\b|settings?\b|config|sessions?\b|models?\b|quota|parser|output|integration|support\b|accounts?\b|"
             r"(?:之前|刚才|昨天|上次|已经|刚|又)?[写做改修弄搞干加提留删审查](?:过|了|好|完|出来|下来?)*的|(?:wrote|made|did|broke|fixed|added|changed|left)\b)")
_ROLE = _rx(rf"{_HELP}(?:{_WORK}|{_WORKS}|{_REVIEW})")

# -- the orders that name nobody. Each counts only as a clause of its own: "a switch to publish without review" is a task
_SO = r"(?:这次|这个|这件|这活|就|也|都|请|先|please|\s){0,8}"
_ORDERS = [(k, v, _rx(p)) for k, v, p in (
    ("split", True, rf"{_SO}(?:你们)?(?:分工|分头|分开|拆开(?:来|同时)?|几家一起)(?:来)?(?:做|干|弄|搞)?{_E}|{_SO}(?:split|divide) (?:it|this|the work)(?: up)?{_E}"),
    ("split", False, rf"{_SO}(?:不要|别|不用)(?:分工|分头|分开|拆)(?:开|做|分)*{_E}|{_SO}don['’]?t split(?: it| this)?(?: up)?{_E}|(?:just )?one (?:ai|agent) only"),
    ("no_review", True, rf"{_SO}(?:不用|不要|别|不需要|不必)(?:再|另外|另请|找?别人|别家|找人|请人)*(?:来)?(?:审查?|复审){_E}|{_SO}不审{_E}|(?:with )?no review(?: needed)?{_E}|"
                        rf"{_SO}skip (?:the )?review{_E}|without (?:a )?review{_E}"),
    ("pace", "fast", rf"(?:这次|这个|这件)(?:要|得|尽量)?快(?:点|一点|些)?{_E}|尽快(?:做|弄|搞|完成)?{_E}|赶时间|很急|(?:i'?m )?in a hurry|asap|as fast as (?:you can|possible)|it'?s urgent"),
    ("pace", "cheap", rf"(?:这次|这个|这件)?(?:要|尽量)?省(?:着)?(?:点|一点|些)(?:用)?\s*(?:token|额度|钱)?{_E}|(?:尽量)?省\s*(?:token|额度|钱){_E}|用(?:最)?便宜的{_E}|"
                      rf"keep it cheap|do it cheaply|save (?:tokens|quota|money)|use the cheapest(?: one| model)?{_E}"),
    ("pace", "best", rf"(?:这次)?用最(?:好|强)的(?:模型|来|做)*{_E}|质量(?:第一|优先)|use the (?:best|strongest)(?: one| model)?{_E}|best quality"),
    ("tell_first", True, rf"{_SO}(?:先说说|先讲讲|先说(?:一下|下)?)(?:你的|你)?(?:打算|想法|思路|计划|方案)?{_E}|先给我?(?:个|一个)?(?:方案|计划){_E}|先别动手{_E}|"
                         rf"{_SO}tell me (?:the plan |your plan |what you(?:'ll| will| plan to) do )?first{_E}|{_SO}(?:show|give) me (?:the|a|your) plan first{_E}|plan first"),
    ("", None, r"(?:谢谢|多谢|辛苦)(?:你|了|啦)*|thanks|thank you|thx|please"))]
# "Codex 和 Claude 写", "Codex and Claude write", "let Claude …": the clause does not begin at that name
_BOUND = re.compile(r"(?:和|或者?|与|跟|还是|、|&|让|叫|请|由|找|用|给|把|的|换成?|\0\s*and|\b(?:or|let|have|get|ask|want|use|to|with|by|but|except|the|a))\s*$", re.I)
_PAIRED = _rx(r"\s*(?:和|或者?|与|跟|还是|、|&|and\b|or\b)\s*@")
_TELL = _rx(r"(?:先说说|先讲讲|先说(?:一下|下)?)")                          # with something behind it: heard, and stays in the task

_STOP = re.compile(r"[，。,;；！!？?\n]+|\.(?=\s|$)")
_JOINT = re.compile(r"\s*(?:然后|接着|之后|再|\band then\b|\band\b|\bthen\b|\bbut\b|\s(?=\0))\s*", re.I)


class _Heard:
    def __init__(self, text: str):
        self.text, self.cuts, self.do_cuts, self.orders = text, [], [], {}
        self.does, self.reviews, self.barred, self.unclear, self.jobs, self.unknown = [], [], [], [], [], []
        self.names, self.flat = [], text
        for m in _NAME.finditer(text):
            agent = next(a for a in (*NAMES, "other") if m[f"is_{a}"])
            model = next((v.lower() for k, v in m.groupdict().items() if v and not k.startswith("is_")), None)
            self.names.append((m.start(), agent if agent != "other" else "", model, m[0]))
            self.flat = self.flat[:m.start()] + "\0" + "\1" * (len(m[0]) - 1) + self.flat[m.end():]          # same length: places stay
        self.flat = re.sub(r"[ \t]{2,}", lambda m: " " + "\1" * (len(m[0]) - 1), self.flat)
        self.task_yet = self.listing = False
        at = 0
        for m in [*_STOP.finditer(text), None]:
            self.clause(at, m.start() if m else len(text), m.end() if m else len(text))
            if m and re.search(r"[。！!？?\n.]", m[0]):
                self.listing = False
            at = m.end() if m else at

    # `flat` is the text with \0 for a name and one space for many, each filled up with \1: places are the same in both
    def fits(self, rule: re.Pattern, a: int, b: int):
        """`rule` on the clause from a to b; its `rest` as a place in the text (b when nothing is left)."""
        piece = self.flat[a:b]
        short = piece.replace("\1", "")
        m = rule.fullmatch(short.strip())
        if not m:
            return None
        rest = m.groupdict().get("rest")
        return (b - self._long(piece, len(rest)) if rest and rest.strip() else b) if rest is not None else b

    @staticmethod
    def _long(piece: str, n: int) -> int:
        """How many letters of `piece` hold its last n, not counting \\1 (and what was stripped at its end)."""
        long = len(piece) - len(piece.rstrip())
        while n:
            long += 1
            n -= piece[-long] != "\1"
        return long

    def who(self, a: int, b: int) -> list:
        return [n for n in self.names if a <= n[0] < b]

    def after(self, at: int, word: str, b: int) -> str:
        return self.flat[at + len(word):b].replace("\1", "")

    def clause(self, a: int, b: int, end: int) -> None:
        while a < b and self.text[a].isspace():
            a += 1
        if a >= b:
            return
        colon = re.search("[:：]", self.text[a:b])
        if colon:                                                        # "分工做：…", "Codex on this: …"
            head, then = a + colon.start(), a + colon.end()
            if self.nameless(a, head, then) or self.order(a, head, then):
                return self.clause(then, b, end)
        if not self.listing and self.nameless(a, b, end):
            return
        for m in _JOINT.finditer(self.flat, a, b):                       # "…and let Claude review it", "Codex 写 Claude 审"
            if self.who(m.end(), b) and not re.fullmatch(_S, self.flat[a:m.start()], re.I) and not (self.flat[m.end()] == "\0" and _BOUND.search(self.flat[a:m.end()].replace("\1", ""))) and self.tail(m.end(), b, end, m.start()):
                return self.clause(a, m.start(), m.start())
        if self.order(a, b, end):
            return
        self.listing = self.listing or bool(colon)
        self.task_yet = True
        if _TELL.match(self.text[a:b]):
            self.orders["tell_first"] = True
        self.leftover(a, b)

    def tail(self, a: int, b: int, end: int, cut_from: int) -> bool:
        """Is the end of a clause an order of its own? What comes before it is then the task, so only "who" counts here."""
        before, self.task_yet = self.task_yet, True
        done = self.order(a, b, end, cut_from)
        self.task_yet = before
        return done

    def leftover(self, a: int, b: int) -> None:
        """Names that are part of a task: said about the task, or to be asked about."""
        for at, agent, model, word in self.who(a, b):
            if not _TOPIC.match(self.after(at, word, b)) and not _ALSO_A_WORD.fullmatch(word) and agent:
                self.unclear.append(agent)

    def nameless(self, a: int, b: int, end: int) -> bool:
        for key, value, rule in _ORDERS:
            if rule.fullmatch(self.text[a:b].strip()):
                if key:
                    self.orders.setdefault(key, value)
                self.cuts.append((a, end))
                return True
        return False

    def add(self, to: list, name: tuple, part: str) -> None:
        if name[1]:
            to.append((name[1], name[2]))
        elif not _ALSO_A_WORD.fullmatch(name[3]) or part:
            self.unknown.append((name[3], part))

    def order(self, a: int, b: int, end: int, cut_from: int | None = None) -> bool:
        """Is the clause an order? Then it is noted, and its words are cut from the task."""
        names, start = self.who(a, b), a if cut_from is None else cut_from
        if not names:
            return False
        first = names[0]

        def cut(rest: int, cuts: list = self.cuts) -> bool:
            cuts.append((start, end if rest >= b else rest))
            if rest < b:
                self.task_yet = True
                self.leftover_in_rest(rest, b)
            return True
        if (rest := self.fits(_BUT, a, b)) is not None:
            self.barred.append(first[1])
            return cut(rest)
        if len(names) > 1 and (rest := self.fits(_SWAP, a, b)) is not None:
            self.barred.append(first[1])
            self.add(self.does, names[1], "do")
            return cut(rest)
        if self.fits(_NOT_REVIEW, a, b) is not None:                  # not this one, or no review at all? asked
            self.unclear.append(first[1])
            self.orders.setdefault("not_review", True)
            return cut(b)
        if any(self.fits(r, a, b) is not None for r in _NOT):
            self.barred.append(first[1])
            return cut(b)
        after = self.after(first[0], first[3], b)
        if _TOPIC.match(after) or _PAIRED.match(after):
            return False
        for rule in _REVIEWS:
            if (rest := self.fits(rule, a, b)) is None:
                continue
            what = rest < b and not re.fullmatch(_REVIEW + _IT, self.text[rest:b].strip(), re.I)
            if what and self.task_yet and not self.does:
                return False                                          # "add a button, let Claude check the log": who knows
            self.add(self.reviews, first, "review")
            if what:                                                  # reviewing this is a job of its own, when nobody writes
                self.jobs.append((start, rest, end))
                self.leftover_in_rest(rest, b)
                return True
            return cut(b)
        rest = self.fits(_LOOKS, a, b)
        if rest is not None and self.task_yet and re.fullmatch(_LOOK + _IT, self.text[rest:b].strip(), re.I):
            self.add(self.reviews, first, "review")
            return cut(b)
        if any(self.fits(r, a, b) is not None for r in _DO_ONLY):
            self.add(self.does, first, "do")
            return cut(b, self.do_cuts)
        if not self.task_yet or self.does:
            for rule in _DO_FREE:
                rest = self.fits(rule, a, b)
                if rest is not None and not (rule is _DO_FREE[2] and _BADLY.search(self.text[rest:b])):
                    self.add(self.does, first, "do")
                    return cut(rest, self.do_cuts)
            if a == 0 and self.flat[a:b].replace("\1", "").strip() == "\0":          # "Codex, add a dark mode"
                self.add(self.does, first, "do")
                return cut(b, self.do_cuts)
        last = names[-1]
        if len(names) == 1 and not _NOT_END.search(self.text[a:last[0]]) and self.fits(_DO_END, a, b) is not None:
            self.add(self.does, last, "do")
            lead = re.search(r"\s*(?:让|由|交给|派给)\s*$", self.text[a:last[0]])
            self.do_cuts.append((a + lead.start(), b))
            self.task_yet = True
            return True
        return False

    def leftover_in_rest(self, a: int, b: int) -> None:
        """Names in what somebody was told to do are part of it, unless they are given something to do as well."""
        for at, agent, _, word in self.who(a, b):
            after = self.after(at, word, b)
            if agent and _ROLE.match(after) and not _TOPIC.match(after):
                self.unclear.append(agent)

    def task(self) -> str:
        """The person's own text without the words of the orders."""
        out, at = [], 0
        for a, b in sorted(self.cuts):
            if a >= at:
                out.append(self.text[at:a])
                at = b
        whole = "".join([*out, self.text[at:]]).strip()
        if not self.cuts or at < len(self.text):
            return whole
        return re.sub(r"[\s，,、;；]+$", "", whole)


def hear(text: str) -> dict:
    """{wish, asks}. wish: what was said clearly, only the keys that were: task, to and reviewer ({agent, model}), no_review,
    not_these, split, pace, tell_first.
    asks: what to ask back before anything starts, in order: {about, agents}, where about is
      unknown   ccx does not work with these; `part` says for what: do | review
      both      named to do it and to stay out of it
      several   these are all to do the work, and it is not split between them
      reviewer  several are to review
      unclear   these were named and it is not clear for what; part "review": not to review, and not said who instead
      task      nothing was said about what is to be done"""
    text = (text or "").strip()
    h = _Heard(text)
    does, reviews, unclear = (list(dict.fromkeys(x)) for x in ([a for a, _ in h.does], [a for a, _ in h.reviews], h.unclear))
    model = {a: m for a, m in [*h.does, *h.reviews] if m}
    barred = [a for a in dict.fromkeys(h.barred) if a]
    not_review = h.orders.pop("not_review", False)

    def worker(a: str) -> dict:
        return {"agent": a, **({"model": model[a]} if a in model else {})}
    wish = dict(h.orders)
    if h.jobs and not does and not barred and len(reviews) == 1 and not h.task_yet:          # "让 Codex 审一下 app.py"
        h.cuts += [(a, rest) for a, rest, _ in h.jobs]
        does, reviews = reviews, []
    elif h.jobs:
        h.cuts += [(a, end) for a, _, end in h.jobs] if does else []
    clash = [a for a in does if a in barred]
    barred = [a for a in barred if a not in reviews]                    # "别让 Claude 写，Claude 审": it only reviews
    if len(does) == 1 and not clash:
        wish["to"] = worker(does[0])
    if len(reviews) == 1:
        wish["reviewer"] = worker(reviews[0])
        wish.pop("no_review", None)
    if [a for a in barred if a not in clash]:
        wish["not_these"] = [a for a in barred if a not in clash]
    if len(does) < 2:                                                   # else who does which part stays in the text
        h.cuts += h.do_cuts
    if task := h.task():
        wish["task"] = task
    asks = [{"about": "unknown", "agents": [n], "part": p} for n, p in dict.fromkeys(h.unknown)]
    if clash:
        asks.append({"about": "both", "agents": clash})
    elif len(does) > 1:
        asks.append({"about": "several", "agents": does})
    if len(reviews) > 1:
        asks.append({"about": "reviewer", "agents": reviews})
    if unclear := [a for a in unclear if a and a not in does + reviews + barred]:
        asks.append({"about": "unclear", "agents": unclear, **({"part": "review"} if not_review else {})})
    if not task:
        asks.append({"about": "task", "agents": []})
    return {"wish": wish, "asks": asks}


def _settled(ask: dict, wish: dict) -> bool:
    """Does the wish answer it already (by a click beside the question)?"""
    doer, reviewer = "to" in wish, bool({"reviewer", "no_review"} & wish.keys())
    chosen = {w.get("agent") for w in (wish.get("to"), wish.get("reviewer")) if w}
    return {"several": doer, "both": doer, "reviewer": reviewer, "task": bool(wish.get("task")), "unclear": set(ask["agents"]) <= chosen,
            "unknown": reviewer if ask.get("part") == "review" else doer}[ask["about"]]


def _same(wish: dict) -> dict | None:
    """The same one to do it and to review it: taken out of `wish`, to be asked about."""
    reviewer = (wish.get("reviewer") or {}).get("agent")
    if not reviewer or reviewer != (wish.get("to") or {}).get("agent"):
        return None
    del wish["reviewer"]
    return {"about": "same", "agents": [reviewer]}


def understand(text: str, wish: dict | None = None, picked: str | None = None) -> dict:
    """{wish, ask} of a sentence and what was clicked beside it, which wins. ask: None, or the first question left.
    A wish that holds the task is whole (it came from an earlier answer): the sentence is not heard again, only the questions
    behind the one that `picked` answers are asked. An unknown `picked` is a ValueError."""
    wish, left = dict(wish or {}), []
    if picked:
        n, _, key = picked.partition("/")
        after = pick(wish, key)
        clicked = {"to"} if key.startswith("do:") else {"reviewer", "no_review"}
        wish = wish if clicked & wish.keys() else after                 # clicked beside the question since: that wins
        left = [] if n == "same" else list(enumerate(hear(text)["asks"]))[int(n) + 1:]
    elif not wish.get("task"):
        got = hear(text)
        clicked, wish = wish, {**got["wish"], **wish}
        left = list(enumerate(got["asks"]))
        if "reviewer" in clicked:
            wish.pop("no_review", None)
        elif clicked.get("no_review"):
            wish.pop("reviewer", None)
    ask = next(({**a, "n": str(n)} for n, a in left if not _settled(a, wish)), None)
    if not ask and (same := _same(wish)):
        ask = {**same, "n": "same"}
    if not ask and not wish.get("task"):
        ask = {"about": "task", "agents": [], "n": "same"}
    return {"wish": wish, "ask": ask}


def choices(wish: dict, ask: dict, agents) -> list[str]:
    """What the person can answer to `ask`, each as the `picked` of the next `understand`. `agents`: the ones ccx can use,
    best first. After the number: do:NAME | review:NAME | as_said (none of it was an order) | any (ccx
    chooses) | no_review."""
    named, about = ask["agents"], ask["about"]
    others = [a for a in agents if a not in named and a not in wish.get("not_these", [])]
    doer, reviewer = ((wish.get(k) or {}).get("agent") for k in ("to", "reviewer"))

    def do(names):
        return ["do:" + a for a in names if a != reviewer]

    def review(names):
        return ["review:" + a for a in names if a != doer]
    keys = {"several": lambda: [*do(named), "any"],
            "unclear": lambda: ["no_review", "any"] if ask.get("part") else [*([] if doer else do(named)), *([] if reviewer else review(named)), "as_said"],
            "reviewer": lambda: review(named),
            "same": lambda: [*review(others), "no_review"],
            "unknown": lambda: [*(review(others) if ask.get("part") == "review" else do(others)), "any"],
            "both": lambda: [*do(named), *([] if reviewer else review(named)), "any"]}.get(about, list)()
    return [f"{ask['n']}/{k}" for k in keys]


def pick(wish: dict, key: str) -> dict:
    """The wish with one answer to a question put in."""
    what, _, agent = key.partition(":")
    if what in ("do", "review") and agent in NAMES:
        left = [a for a in wish.get("not_these", []) if a != agent]
        wish = {**{k: v for k, v in wish.items() if k != "not_these"}, **({"not_these": left} if left else {})}
        if what == "do":
            return {**wish, "to": {"agent": agent}}
        return {**{k: v for k, v in wish.items() if k != "no_review"}, "reviewer": {"agent": agent}}
    if key == "no_review":
        return {**{k: v for k, v in wish.items() if k != "reviewer"}, "no_review": True}
    if key in ("as_said", "any"):
        return dict(wish)
    raise ValueError(key)
