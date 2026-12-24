"""What a sentence asks for besides the task itself: who does it, who reviews, whom to leave out, split or not, fast or
cheap, "tell me first". Fixed rules, no model call; text in, a `wish` out (the shared interface's word for it).

An order is a clause that says nothing else: "Codex 写", "Claude reviews", "别用 Codex", "no review". Only such whole clauses
are left out of the task; everything else stays in it letter by letter. One longer form counts too, at the beginning: "让
Codex 把…", "have Codex fix …" says who does it (and stays in the task). Any other name is asked about, unless it plainly is a
part of the task ("the Codex log", "what Codex wrote", a name in quotes). When in doubt: ask."""
from __future__ import annotations

import re

# what people call them; a model word names its company too
NAMES = {
    "claude": r"claude(?:\s*code)?(?:\s*的?\s*(?P<claude>opus|sonnet|haiku|fable))?|(?P<claude2>opus|sonnet|haiku|fable)|克劳德",
    "codex": r"codex|(?:chat)?gpt",
    "antigravity": r"(?:google\s*)?antigravity|gemini(?:\s*(?P<antigravity>pro|flash))?|反重力",
}
OTHERS = r"kimi|qwen|千问|通义|copilot|grok|deep\s?seek|豆包|智谱|glm(?:-?[\d.]+)?|cursor|gpt[- ]?\d[\w.-]*"
_NAME = re.compile(r"(?<![A-Za-z0-9_./\\-])(?:" + "|".join(f"(?P<is_{a}>{p})" for a, p in {"other": OTHERS, **NAMES}.items()) + r")(?![A-Za-z0-9_/\\-]|\.[A-Za-z])", re.I)
_A_WORD = re.compile(r"opus|sonnet|haiku|fable|[Cc]ursor")                    # "write a haiku": outside an order it names nobody


def _rx(*patterns: str) -> re.Pattern:
    """`@` stands for a name (one \\0 in place of every name before matching)."""
    return re.compile("|".join(f"(?:{p})" for p in patterns).replace("@", "\0"), re.I)


_S = r"(?:嗯|呃|啊|那|这次|就|请|麻烦|帮我|你|然后|最后|再|[写做改修干弄]完了?(?:以后|之后|后)?|so|ok(?:ay)?|please|and|then|\s){0,8}"
_E = r"(?:吧|呗|哈|啊|就行|就好|就可以|即可|please|this time|\s){0,4}"
_HELP = r"(?:来|去|负责|帮我|帮忙|\s){0,4}"
_DOES = r"(?:写|做|改|修|干|弄|搞|实现|开发)(?:代码|这个|它)?"
_DO_IT = r"(?:write|do|code|build|implement|fix|handle)(?: it| this| the code)"
_CHECK = r"(?:审|复审|审查|审核|复核|检查|把关|验收|过一遍|过一下|过目)(?:一下|一遍|一次)?(?:代码|改动|它)?"
_THE = r"(?: it| this| the code| the changes?| everything)?"
_DO = _rx(rf"{_S}(?:让|叫|请|由|交给|派给|用|换|换成)?\s*@{_HELP}{_DOES}{_E}", rf"{_S}(?:由|交给|派给|用)\s*@{_E}", rf"{_S}@ (?:writes?|codes?|does|builds?|implements?|fixes)(?: it| this| the code)?{_E}",
          rf"{_S}(?:let|have) @ {_DO_IT}{_E}", rf"{_S}(?:get|ask) @ to {_DO_IT}{_E}", rf"{_S}(?:use|using|with|(?:written|done) by) @{_E}")
_REVIEW = _rx(rf"{_S}(?:让|叫|请|由|给|交给|用|换|换成)?\s*@{_HELP}{_CHECK}{_E}", rf"{_S}@ (?:reviews?|checks?){_THE}{_E}", rf"{_S}(?:let|have) @ (?:review|check){_THE}{_E}",
              rf"{_S}(?:get|ask) @ to (?:review|check){_THE}{_E}", rf"{_S}reviewed by @{_E}", r"\s*[写做改修干弄]完了?(?:以后|之后|后)?\s*(?:再)?(?:让|叫|请|给)\s*@\s*(?:帮我)?(?:看看|看一下|看一眼|看一遍|瞅一眼|瞅瞅)" + _E)
_NO = r"(?:别再|不要再|别|不要|不用|don['’]?t|do not|never)"
_BAN = _rx(rf"{_S}{_NO}\s*(?:用|找|use)?\s*@\s*(?:了|参与)?{_E}", rf"{_S}(?:not|no|without) @{_E}", rf"{_S}除了\s*@\s*(?:以外|之外)?\s*(?:谁|哪家|别的|其他)?都(?:行|可以){_E}",
           rf"{_S}(?:use )?any(?:one|body| ai| agent) (?:but|except) @{_E}")
_BAN_DO = _rx(rf"{_S}{_NO}\s*(?:让|叫|用|找)\s*@{_HELP}(?:{_DOES}|碰|参与)\s*了?{_E}", rf"{_S}{_NO} (?:let|have) @ (?:{_DO_IT}|touch (?:it|this)){_E}")
_NOT_REVIEW = _rx(rf"{_S}(?:{_NO}|不需要|无需|不必|跳过)\s*(?:让|叫|找|用)?\s*@{_HELP}{_CHECK}\s*了?{_E}", rf"{_S}(?:{_NO} (?:let|have|need)|without|skip|no) @(?: to)? (?:review|check)(?:ing)?{_THE}{_E}")
# at the beginning, with the task behind it
_LEAD = _rx(rf"{_S}(?:让|叫|请|用)\s*@{_HELP}(?:把.|给(?!的|了|出|过)..|(?:修复|修|改|写|做|加|添加|删|重构|重写|优化|翻译|实现|开发|整理|升级|更新|查|看|检查|审|调|换|拆|补|生成|搭|解释|分析)"
            r"(?!的|了|过|完|好|错|出|得|不|法|成|失败|有)..).*",
            rf"{_S}(?:(?:can|could) you )?(?:(?:let|have) @|(?:get|ask|use) @ to) (?:fix|add|write|build|make|refactor|rewrite|implement|create|update|change|remove|rename|move|clean|translate|explain|"
            r"review|check|find|look at|investigate|document|migrate|upgrade) \S.*")
_TOPIC = _rx(r"\s*(?:的(?!话)|['’]s\b|api\b|sdk\b|cli\b|mcp\b|接口|适配器|插件|模型|日志|文档|命令|设置|配置|额度|账号|对话|会话|记录|登录|支持|集成|别名|"
             r"adapters?\b|plugins?\b|logs?\b|docs?\b|settings?\b|config|sessions?\b|models?\b|quota|parser|output|integration|support\b|accounts?\b|"
             r"(?:之前|刚才|昨天|上次|已经|刚|又)?[写做改修弄搞干加提留删审查](?:过|了|好|完|出来|下来?)*的|(?:wrote|made|did|broke|fixed|added|changed|left)\b)")
_PAIR = re.compile(r"\0\s*(?:和|或者?|与|跟|还是|、|/|&|and\b|or\b)\s*(?=\0)", re.I)

# -- the orders that name nobody
_SO = r"(?:这次|这个|这件|这活|就|也|都|请|先|please|\s){0,4}"
_ORDERS = [(k, v, _rx(p)) for k, v, p in (
    ("split", True, rf"{_SO}(?:你们)?(?:分工|分头|分开|拆开(?:来|同时)?|几家一起)(?:来)?(?:做|干|弄|搞){_E}|{_SO}(?:split|divide) (?:it|this|the work)(?: up)?{_E}"),
    ("split", False, rf"{_SO}(?:不要|别|不用)(?:分工|分头|分开|拆)(?:开|做|分)*{_E}|{_SO}don['’]?t split(?: it| this)?(?: up)?{_E}|(?:just )?one (?:ai|agent) only"),
    ("no_review", True, rf"{_SO}(?:不用|不要|别|不需要|不必)(?:再|另外|另请|找?别人|别家|找人|请人)*(?:来)?(?:审查?|复审)了?{_E}|{_SO}不审{_E}|(?:with )?no review(?: needed)?{_E}|"
                        rf"{_SO}skip (?:the )?review{_E}|without (?:a )?review{_E}"),
    ("pace", "fast", rf"(?:这次|这个|这件)(?:要|得|尽量)?快(?:点|一点|些)?{_E}|尽快(?:做|弄|搞|完成)?{_E}|赶时间|很急|(?:i'?m )?in a hurry|asap|as fast as (?:you can|possible)|it'?s urgent"),
    ("pace", "cheap", rf"(?:这次|这个|这件)(?:要|尽量)?省(?:着)?(?:点|一点|些)(?:用)?\s*(?:token|额度|钱)?{_E}|(?:尽量)?省(?:点|一点|些)?\s*(?:token|额度|钱){_E}|用(?:最)?便宜的{_E}|"
                      rf"keep it cheap|do it cheaply|save (?:tokens|quota|money)|use the cheapest(?: one| model)?{_E}"),
    ("pace", "best", rf"(?:这次)?用最(?:好|强)的(?:模型|来|做)*{_E}|质量(?:第一|优先)|use the (?:best|strongest)(?: one| model)?{_E}|best quality"),
    ("tell_first", True, rf"{_SO}(?:先说说|先讲讲|先说(?:一下|下)?)(?:你的|你)?(?:打算|想法|思路|计划|方案)?{_E}|先(?:给我?|出)(?:个|一个)?(?:方案|计划){_E}|先别动手{_E}|"
                         rf"{_SO}tell me (?:the plan |your plan |what you(?:'ll| will| plan to) do )?first{_E}|{_SO}(?:show|give) me (?:the|a|your) plan first{_E}|plan first"),
    ("", None, r"(?:谢谢|多谢|辛苦)(?:你|了|啦)*|thanks|thank you|thx|please"))]
_TELL = re.compile(r"\s*(?:先说说|先讲讲|先说一?下)")                            # with something behind it, at the very beginning

_STOP = re.compile(r"[，。,;；！!？?\n:：]+|\.(?=\s|$)")
_ENDS = re.compile(r"[。！!？?\n.]")
_WHEN = re.compile(r"\b(?:when(?:ever)?|if|once|after|before|every|each|unless|while|until)\b|当(?![前天地作成])|如果|要是|万一|每(?:次|当|天|晚|周|个?月|小时)|一旦|只要|点一下|的时候|[时后]\s*$", re.I)      # what follows happens later, not now
_QUOTED = re.compile(r"「[^」\n]{1,300}」|『[^』\n]{1,300}』|“[^”\n]{1,300}”|\"[^\"\n]{1,300}\"|`[^`\n]{1,300}`|《[^》\n]{1,300}》|```.*?```", re.S)
_LONGEST = 80                # an order is short; a longer clause is not looked at as one


class _Heard:
    def __init__(self, text: str):
        self.text, self.cuts, self.orders = text, [], {}
        self.does, self.reviews, self.barred, self.not_do, self.asks = [], [], [], [], []
        # the same length, without what stands in quotes; a name alone in quotes is still a name
        self.plain = _QUOTED.sub(lambda m: m[0] if _NAME.fullmatch(m[0][1:-1].strip()) else "x" * len(m[0]), text)
        self.first, self.tasks, self.later, self.listing = True, 0, False, False
        at = 0
        for m in [*_STOP.finditer(self.plain), None]:
            b, end = (m.start(), m.end()) if m else (len(text), len(text))
            if self.plain[at:b].strip() and not self.clause(at, b, end):
                self.first, self.tasks = False, self.tasks + 1
                self.later = self.later or bool(_WHEN.search(self.plain[at:b]))
                self.listing = self.listing or bool(m and m[0].strip()[-1:] in (":", "："))
            if m and _ENDS.search(m[0]):
                self.tasks, self.later, self.listing = 0, False, False
            at = end

    def clause(self, a: int, b: int, end: int) -> bool:
        """Note what the clause says. True when it is nothing but an order: then it is not a part of the task."""
        names = []
        for m in _NAME.finditer(self.plain, a, b):
            agent = next(k for k in ("other", *NAMES) if m[f"is_{k}"])
            model = next((v.lower() for k, v in m.groupdict().items() if v and not k.startswith("is_")), None)
            names.append(("" if agent == "other" else agent, model, m[0], m.start() - a, m.end() - a))
        flat, at = "", 0
        for *_, i, j in names:
            flat, at = flat + self.plain[a:b][at:i] + "\0", j
        flat = re.sub(r"[ \t]+", " ", (flat + self.plain[a:b][at:]).translate({ord(c): None for c in "「」『』“”\"`《》"})).strip()
        now = not self.later and not self.listing                       # "whenever it fails, …" and "three buttons: …" are the task
        if len(flat) <= _LONGEST and (self.nameless(flat, now) if not names else now and self.order(flat, names)):
            self.cuts.append((a, end))
            return True
        lead = now and self.first and names and _LEAD.match(flat[:400])
        if lead:
            self.add(self.does, names[0], "do")
        if self.first and _TELL.match(flat):
            self.orders["tell_first"] = True
        self.others(flat, names, 1 if lead else 0)
        return False

    def nameless(self, flat: str, now: bool) -> bool:
        for key, value, rule in _ORDERS:
            if not rule.fullmatch(flat):
                continue
            if key == "no_review" and (not now or self.tasks > 1):       # "buttons Approve, Reject, Skip review"
                self.asks.append({"about": "no_review", "agents": []})
                return False
            if key and now:
                self.orders.setdefault(key, value)
            return now
        return False

    def order(self, flat: str, names: list) -> bool:
        """The whole clause is one order, or several in a row ("Codex 写 Claude 审")."""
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
        for kind, name in zip(found, names):
            if kind == "not_review":
                self.asks.append({"about": "unclear", "agents": [name[0]], "part": "review"} if name[0] else {"about": "unknown", "agents": [name[2]], "part": "review"})
            elif kind in ("does", "reviews"):
                self.add(getattr(self, kind), name, "do" if kind == "does" else "review")
            elif name[0]:
                getattr(self, kind).append(name[0])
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
        at, together = -1, []
        for i, (agent, model, word, *_) in enumerate(names):
            at = flat.index("\0", at + 1)
            pair = _PAIR.match(flat, at)
            if i < skip or (not pair and not together and _TOPIC.match(flat, at + 1)) or _A_WORD.fullmatch(word):
                together = []
                continue
            together.append((agent, model, word))
            if pair:
                continue
            for who in [w for w in together if not w[0]]:
                self.asks.append({"about": "unknown", "agents": [who[2]], "part": "do"})
            if known := [w for w in together if w[0]]:
                self.asks.append({"about": "unclear", "agents": list(dict.fromkeys(w[0] for w in known)), "models": {w[0]: w[1] for w in known if w[1]}})
            together = []

    def task(self) -> str:
        """The person's own text without the clauses that are nothing but an order."""
        out, at = [], 0
        for a, b in self.cuts:
            out.append(self.text[at:a])
            at = b
        whole = "".join([*out, self.text[at:]]).strip()
        return re.sub(r"[\s，,、;；:：]+$", "", whole) if self.cuts and at >= len(self.text) else whole


def hear(text: str) -> dict:
    """{wish, asks}. wish: what was said clearly, only the keys that were: task, to and reviewer ({agent, model}), no_review,
    not_these, split, pace, tell_first.
    asks: what to ask back before anything starts, in order: {about, agents}, and `models` that were named with them. about:
      unknown   ccx does not work with this one; `part` says for what: do | review
      both      named and ruled out at once
      several   these are all to do the work, and it is not split between them
      reviewer  several are to review
      unclear   this one was named (or these, together) and it is not clear for what; part "review": it is not to review, and
                nobody said who is to instead
      no_review "no review" was said where it may be a part of the task
      task      nothing was said about what is to be done"""
    h = _Heard((text or "").strip())
    wish = dict(h.orders)
    does, reviews = (list(dict.fromkeys(x)) for x in (h.does, h.reviews))
    doers, reviewers = (list(dict.fromkeys(a for a, _ in x)) for x in (does, reviews))

    def worker(named: tuple) -> dict:
        return {"agent": named[0], **({"model": named[1]} if named[1] else {})}

    def ask(about: str, named: list) -> dict:
        return {"about": about, "agents": list(dict.fromkeys(a for a, _ in named)), **({"models": m} if (m := {a: m for a, m in named if m}) else {})}
    clash = [n for n in does if n[0] in h.barred + h.not_do] + [n for n in reviews if n[0] in h.barred]
    does, reviews = ([n for n in x if n not in clash] for x in (does, reviews))
    if len(does) == 1:
        wish["to"] = worker(does[0])
    if len(reviews) == 1:
        wish["reviewer"] = worker(reviews[0])
    if reviews:
        wish.pop("no_review", None)
    if out := [a for a in dict.fromkeys(h.barred + h.not_do) if a not in reviewers and a not in [n[0] for n in clash]]:
        wish["not_these"] = out
    if task := h.task():
        wish["task"] = task
    asks = []
    for a in h.asks:
        said = a["about"] == "unclear" and not a.get("part") and set(a["agents"]) <= {*doers, *reviewers, *h.barred, *h.not_do}
        a = {k: v for k, v in a.items() if v or k != "models"}
        if not said and a not in asks:
            asks.append(a)
    asks += [ask("both", clash)] * bool(clash) + [ask("several", does)] * (len(does) > 1) + [ask("reviewer", reviews)] * (len(reviews) > 1)
    if not task:
        asks.append({"about": "task", "agents": []})
    return {"wish": wish, "asks": asks}


def _settled(ask: dict, wish: dict) -> bool:
    """Does the wish answer it already (by a click beside the question)?"""
    doer, reviewer = "to" in wish, bool({"reviewer", "no_review"} & wish.keys())
    chosen = {w.get("agent") for w in (wish.get("to"), wish.get("reviewer")) if w}
    about = "review" if ask.get("part") == "review" else ask["about"]
    return {"several": doer, "unknown": doer, "review": reviewer, "reviewer": reviewer, "no_review": reviewer, "task": bool(wish.get("task")),
            "both": set(ask["agents"]) <= {*chosen, *wish.get("not_these", [])}, "unclear": set(ask["agents"]) <= {*chosen, *wish.get("not_these", [])}}[about]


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
        clicked = {"to"} if key.startswith("do:") else {"reviewer", "no_review"} if key.startswith(("review:", "no_review")) else set()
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
    best first. After the number: do:NAME | review:NAME | not:NAME | as_said (none of it was an order) | any (ccx
    chooses) | no_review."""
    named, about = ask["agents"], ask["about"]
    others = [a for a in agents if a not in named and a not in wish.get("not_these", [])]
    doer, reviewer = ((wish.get(k) or {}).get("agent") for k in ("to", "reviewer"))

    models = ask.get("models", {})

    def keys_for(what: str, names, but: str | None) -> list[str]:
        return [f"{what}:{a}" + (f"/{models[a]}" if a in models else "") for a in names if a != but]

    def do(names):
        return [] if doer else keys_for("do", names, reviewer)

    def review(names):
        return [] if reviewer else keys_for("review", names, doer)
    no = ["not:" + a for a in named]
    keys = {"several": lambda: [*do(named), "any"],
            "unclear": lambda: [*review(others), "no_review"] if ask.get("part") else [*do(named), *review(named), *no, "as_said"],
            "no_review": lambda: ["no_review", "as_said"],
            "reviewer": lambda: review(named),
            "same": lambda: [*review(others), "no_review"],
            "unknown": lambda: [*(review(others) if ask.get("part") == "review" else do(others)), "any"],
            "both": lambda: [*do(named), *review(named), *no]}.get(about, list)()
    return [f"{ask['n']}/{k}" for k in keys]


def pick(wish: dict, key: str) -> dict:
    """The wish with one answer to a question put in."""
    what, _, who = key.partition(":")
    agent, slash, model = who.partition("/")
    if what == "not" and who in NAMES:
        return {**wish, "not_these": [*[a for a in wish.get("not_these", []) if a != who], who]}
    if what in ("do", "review") and agent in NAMES and bool(slash) == bool(re.fullmatch(r"[\w.-]{1,40}", model)):
        left = [a for a in wish.get("not_these", []) if a != agent]
        wish = {**{k: v for k, v in wish.items() if k != "not_these"}, **({"not_these": left} if left else {})}
        if what == "do":
            return {**wish, "to": {"agent": agent, **({"model": model} if model else {})}}
        return {**{k: v for k, v in wish.items() if k != "no_review"}, "reviewer": {"agent": agent, **({"model": model} if model else {})}}
    if key == "no_review":
        return {**{k: v for k, v in wish.items() if k != "reviewer"}, "no_review": True}
    if key in ("as_said", "any"):
        return dict(wish)
    raise ValueError(key)
