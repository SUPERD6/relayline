"""Made-up projects, AIs and jobs for `ccx ui --chat --demo`: the page's whole life without an AI, a login or a cost. It lives
in memory and ends with the page. It answers the calls of the shared interface that the page uses, in the interface's fields and
words. The rules that pick who does what here are for the show only; a text with two languages is {"zh": ..., "en": ...}."""
from __future__ import annotations

import secrets
import threading
import time

from . import hear, modes


def _w(zh: str, en: str) -> dict:
    return {"zh": zh, "en": en}


# agent, model, what one job of size small / big costs, made up
MODELS = {"claude": [("sonnet", .12, .62), ("opus", .28, 1.4), ("haiku", .04, .2)],
          "codex": [("gpt-6.3-astra", .1, .55)],
          "antigravity": [("gemini-pro", .09, .5)]}
LABEL = {"claude": "Claude", "codex": "Codex", "antigravity": "Antigravity"}
STEPS = (("does", 0), ("check", 9), ("reviews", 13), ("done", 21))       # seconds after the start
PLAN_TTL_S, KEEP = 900, 200
PROJECTS = [{"id": "p-shop", "name": "shop-api", "git": True}, {"id": "p-docs", "name": "docs-site", "git": True},
            {"id": "p-photos", "name": "photos", "git": False}]
BIG = ("重构", "支付", "付款", "迁移", "数据库", "登录", "结算", "整个", "refactor", "payment", "migrat", "database", "login", "checkout", "whole")


def _files(*rows) -> list[dict]:
    return [{"path": p, "change": "changed", "added": a, "removed": r} for p, a, r in rows]


def _by(agent: str, model: str) -> dict:
    return {"agent": agent, "model": model}


def _question() -> dict:
    return {"id": "n-41", "kind": "question", "ask": _w("折扣码过期按哪个时区算？", "Which time zone decides when a code expires?"),
            "options": [{"key": "shop", "say": _w("店铺当地时间", "The shop's local time"), "means": _w("按店铺所在地的半夜过期", "codes end at midnight where the shop is"), "recommended": True},
                        {"key": "utc", "say": _w("统一用 UTC", "UTC everywhere"), "means": _w("所有人同一刻过期", "codes end at the same moment for everybody"), "recommended": False}],
            "meanwhile": _w("先按店铺当地时间写着，你选了别的再改。", "it goes on with the shop's local time and changes it if you choose otherwise.")}


def _seed(now: float) -> list[dict]:
    m = 60
    base = {"project": "p-shop", "mode": "write", "state": "done", "phase": None, "reviewer": None, "asked": None, "step": None, "need": None, "usd": None,
            "live": None, "taken": None, "undone": False, "undoable": True, "proof": "not_yet", "check": "missing", "ended": None}
    codex, sonnet = _by("codex", "gpt-6.3-astra"), _by("claude", "sonnet")
    return [{**base, **j} for j in (
        {"id": "s1", "title": _w("加折扣码功能", "Add discount codes"), "state": "blocked", "proof": "unfinished", "by": codex, "reviewer": sonnet,
         "started": now - 14 * m, "at": now - 3 * m, "usd": .31, "need": {**_question(), "since": now - 3 * m}},
        {"id": "s2", "title": _w("登录页加「记住我」", "“Remember me” on the login page"), "state": "running", "phase": "does", "check": "not_yet",
         "by": sonnet, "started": now - 4 * m, "at": now - 20, "usd": .07,
         "step": _w("刚跑完登录的测试，正在改页面。", "Just ran the login tests, now changing the page.")},
        {"id": "s3", "title": _w("换新的汇率接口", "Move to the new exchange-rate API"), "state": "running", "phase": "reviews", "check": "passed",
         "by": codex, "reviewer": sonnet, "started": now - 26 * m, "at": now - 50, "usd": .48,
         "asked": _w("旧的汇率接口月底停用，换成新的，金额不能算错。", "The old exchange-rate API ends this month. Move to the new one; amounts must stay right."),
         "step": _w("在看四舍五入那几行。", "Looking at the lines that round amounts.")},
        {"id": "s4", "title": _w("修折扣码为空时的报错", "Fix the error on an empty discount code"), "state": "said_done", "by": codex,
         "started": now - 71 * m, "at": now - 62 * m, "ended": now - 62 * m, "usd": .11, "proof": "own_word", "check": "passed",
         "proof_why": _w("测试跑过了，但看不出有没有测到改的那几行。", "The tests passed; whether they touch the changed lines is not known."),
         "result": {"said": _w("没填折扣码时直接跳过，不再去算过期时间。", "With no code, the expiry is no longer looked up."),
                    "check_ran": "pytest tests/test_checkout.py", "files": _files(("checkout.py", 4, 1), ("tests/test_checkout.py", 12, 0))}},
        {"id": "s5", "project": "p-docs", "title": _w("重写安装说明第一页", "Rewrite the first install page"), "state": "not_reviewed_yet",
         "by": sonnet, "started": now - 160 * m, "at": now - 140 * m, "ended": now - 140 * m, "usd": .22, "proof": "not_reviewed",
         "proof_why": _w("能审它的两家现在都没空。有空了会自动补审。", "Neither AI that could review it is free. The review follows by itself."),
         "owed": {"since": now - 140 * m, "waiting_for": ["codex", "antigravity"]},
         "moved": {"from": _by("antigravity", "gemini-pro"), "to": sonnet, "why": _w("额度用完了", "its quota ran out")},
         "result": {"said": _w("第一页改成三步，补上了 Windows 的做法。", "The first page is now three steps and covers Windows."), "why_review": "none_free",
                    "files": _files(("install.md", 41, 67))}},
        {"id": "s6", "title": _w("没有地址的订单不收", "Refuse orders without an address"), "by": codex, "reviewer": sonnet,
         "started": now - 300 * m, "at": now - 270 * m, "ended": now - 280 * m, "usd": .58, "taken": "yes", "proof": "checked", "check": "passed",
         "proof_why": _w("另一家审过，通过了；ccx 自己跑的测试也过了。", "Another company reviewed and passed it; the tests ccx ran passed too."),
         "result": {"said": _w("没有地址的订单会被拒绝，并说明缺了哪一项。", "Orders without an address are refused, and the message names what is missing."), "why_review": "big",
                    "check_ran": "pytest tests/test_orders.py", "files": _files(("orders.py", 14, 2), ("tests/test_orders.py", 21, 0)),
                    "reviewer_said": _w("改过以后是对的，提示也说得清楚。", "Right after the fix, and the message is clear."),
                    "findings": [{"say": _w("只填了空格的地址还是会收。", "An address of only spaces was still taken."), "found_by": sonnet, "must": True, "fixed": "yes"}]}},
    )]


class Problem(Exception):
    def __init__(self, code: str, say: dict):
        super().__init__(code)
        self.code, self.say = code, say


GONE = Problem("not_found", _w("它已经不在了。", "It is no longer there."))
LATE = Problem("changed", _w("你看过之后它又变了，请再看一眼。", "It has gone on since you looked. Look again."))
BAD = Problem("bad_request", _w("请求写得不对。", "The request is not written right."))


class Sample:
    def __init__(self, now=time.time):
        self.now, self.n = now, 0
        self.jobs = _seed(now())
        self.plans: dict[str, dict] = {}
        self.confirms: dict[str, dict] = {}
        self.answered: dict[str, tuple] = {}         # request_id -> what was asked and answered: the same wish is not done twice
        self.seen: dict[str, tuple] = {}
        self.news = 0
        self.lock = threading.RLock()

    def call(self, name: str, asked: dict) -> dict:
        lang = "zh" if asked.get("lang") == "zh" else "en"
        head = {"version": 1, "at": self.now(), "made_up": True}
        try:
            if name == "changes":
                out = self._changes(asked)
            else:
                with self.lock:
                    rid = asked.get("request_id")
                    if rid is not None and (not isinstance(rid, str) or not rid):
                        raise BAD
                    sign = repr((name, sorted((k, v) for k, v in asked.items() if k != "lang")))
                    if rid in self.answered:
                        before, out = self.answered[rid]
                        if before != sign:                               # one id, two different wishes
                            raise BAD
                        out = {**out, "again": True}
                    else:
                        out = getattr(self, "_" + name)(asked)
                        if rid:
                            self.answered[rid] = sign, out
                            while len(self.answered) > KEEP:
                                del self.answered[next(iter(self.answered))]
        except Problem as e:
            return {**head, "ok": False, "error": {"code": e.code, "say": e.say[lang]}}
        return {**head, "ok": True, "data": _said(out, lang)}

    # -- reading

    def _look(self, asked: dict) -> dict:
        self._tell()
        only, limit = asked.get("only"), asked.get("limit", 30)
        if type(limit) is not int or not 0 < limit <= 200 or not (only is None or isinstance(only, list)):
            raise BAD
        order = ["needs_you", "doing", "reviewing", "ended"]
        rows = sorted(map(self._row, self.jobs), key=lambda r: (order.index(r["lane"]), "taken" in r or "undone" in r, -r["changed_at"]))
        last = {p["id"]: max((j["at"] for j in self.jobs if j["project"] == p["id"]), default=0) for p in PROJECTS}
        spent = {a: round(sum(j["usd"] or 0 for j in self.jobs if j["by"]["agent"] == a), 2) for a in MODELS}
        total = round(sum(spent.values()), 2)
        out = {"projects": [{**p, "last_at": last[p["id"]]} if last[p["id"]] else p for p in sorted(PROJECTS, key=lambda p: -last[p["id"]])],
               "agents": self._agents(rows), "jobs": rows[:limit], "needs": [self._need(j) for j in self.jobs if j["need"]],
               "spend": {"day": time.strftime("%Y-%m-%d", time.localtime(self.now())), "spent": {"usd": total}, "job_cap": 2.0, "by_agent": [{"agent": a, "spent": {"usd": v}} for a, v in spent.items() if v]}}
        if only is not None:
            out = {k: v for k, v in out.items() if k in only}
        if "jobs" in out:
            out["counts"] = {k: sum(r["lane"] == k for r in rows) for k in order}
            if len(rows) > limit:
                out["more"] = str(limit)
        return {**out, "upto": str(self.news)}

    def _job(self, asked: dict) -> dict:
        j = self._tick(self._find(asked.get("id")))
        r = j.get("result") or {}
        return {"job": self._row(j), "asked": j["asked"] or j["title"], "files": r.get("files", []), "files_from": "record", "steps": self._steps(j, r),
                "why_review": r.get("why_review") or j.get("why_review") or ("big" if j["reviewer"] else "small"),
                "sessions": [{"agent": j["by"]["agent"], "id": f"3f2a-{j['id']}"}], **{k: r[k] for k in ("said", "check_ran", "reviewer_said", "findings") if r.get(k) is not None}}

    @staticmethod
    def _steps(j: dict, r: dict) -> list[dict]:
        over = j["state"] in ("done", "said_done", "not_reviewed_yet")
        return [{"what": "wrote", "who": "ai", "by": j["by"], "at": j["started"], "say": r.get("said") or _w("开始做。", "It began.")},
                *([{"what": "handed_over", "who": "ccx", "by": j["moved"]["to"], "say": j["moved"]["why"]}] if j.get("moved") else []),
                *([{"what": "checked", "who": "ccx", "say": r["check_ran"], "ok": True}] if over and r.get("check_ran") else []),
                *([{"what": "reviewed", "who": "ai", "by": j["reviewer"], "say": r["reviewer_said"], "ok": True}] if over and r.get("reviewer_said") else []),
                *([{"what": "taken", "who": "page", "at": j["at"], "say": _w("你收下了。", "You took it.")}] if j["taken"] in ("yes", "unreviewed") else []),
                *([{"what": "undone", "who": "page", "at": j["at"], "say": _w("你撤回了。", "You undid it."), "ok": True}] if j["undone"] else [])]

    def _changes(self, asked: dict) -> dict:
        since, wait = asked.get("since"), asked.get("wait", 0)
        if not isinstance(since, str) or not since.isdigit() or type(wait) is not int:
            raise BAD
        until = time.monotonic() + min(max(wait, 0), 50)
        while True:
            with self.lock:
                self._tell()
                if self.news != int(since) or time.monotonic() >= until:
                    fresh = [self._row(j) for j in self.jobs if self.seen[j["id"]][0] > int(since)]
                    return {"jobs": fresh, "again": ["agents", "spend", "needs"] if fresh else [], "upto": str(self.news), "more": False}
            time.sleep(.25)

    def _tell(self) -> None:
        """Let the clock go on, and note which jobs look different from last time."""
        for j in self.jobs:
            self._tick(j)
            sign = (self._rev(j), str(j["step"]), j["at"])
            if self.seen.get(j["id"], (0, None))[1] != sign:
                self.news += 1
                self.seen[j["id"]] = (self.news, sign)

    @staticmethod
    def _rev(j: dict) -> str:
        """Changes with what there is to accept, and not with time or cost."""
        return "-".join(str(x) for x in ("r", j["state"], j["phase"], j["taken"], j["undone"], j["ended"], (j["need"] or {}).get("id")) if x)

    def _find(self, job_id) -> dict:
        for j in self.jobs:
            if j["id"] == job_id:
                return j
        raise GONE

    @staticmethod
    def _lane(j: dict) -> str:
        return "needs_you" if j["need"] else "reviewing" if j["state"] == "not_reviewed_yet" and not (j["taken"] or j["undone"]) or (j["state"] == "running" and j["phase"] == "reviews") \
            else "doing" if j["state"] == "running" else "ended"

    def _row(self, j: dict) -> dict:
        can = ["answer", "stop"] if j["need"] else ["stop"] if j["state"] == "running" else ["go_on"] if j["state"] == "stopped" else \
            ["go_on", "bring_back"] if j["undone"] else [*([] if j["taken"] else ["accept"]), "go_on", *(["undo"] if j["undoable"] else [])]
        row = {"id": j["id"], "rev": self._rev(j), "project": j["project"], "title": j["title"], "state": j["state"], "lane": self._lane(j), "proof": j["proof"],
               "by": j["by"], "asked_by": "user", "mode": j["mode"], "check": j["check"], "review": self._review(j), "spent": {} if j["usd"] is None else {"usd": j["usd"]},
               "changed_at": j["at"], "started_at": j["started"], "can": can}
        for k in ("reviewer", "step", "proof_why", "taken", "undone", "moved", "owed"):
            if j.get(k):
                row[k] = j[k]
        if j["need"]:
            row["need"] = j["need"]["id"]
        return row

    @staticmethod
    def _review(j: dict) -> str:
        if j["proof"] == "not_reviewed":
            return "owed"
        return "skipped" if not j["reviewer"] else "passed" if j["state"] == "done" else "not_yet"

    @staticmethod
    def _need(j: dict) -> dict:
        return {**j["need"], "project": j["project"], "job": j["id"]}

    def _agents(self, rows: list[dict]) -> list[dict]:
        now, hour, out = self.now(), 3600, []
        for agent, left, week, resets in (("claude", 64, 71, 2.2), ("codex", 31, 55, 1.4), ("antigravity", 0, 20, 3.6)):
            doing = [{"job": r["id"], "title": r["title"], "part": "reviews" if r["lane"] == "reviewing" else "does"} for r in rows if r["state"] == "running" and
                     (r["by"]["agent"] == agent if r["lane"] == "doing" else r.get("reviewer", {}).get("agent") == agent)]
            a = {"agent": agent, "installed": True, "signed_in": "yes", "usable": "yes" if left else "no", "last": False, "why": "",
                 "models": [m[0] for m in MODELS[agent]], "doing": doing,
                 "quota": [{"minutes": 300, "left_pct": left, "resets_at": now + resets * hour, "read_at": now - 60, "old": False},
                           {"minutes": 10080, "left_pct": week, "resets_at": now + 74 * hour, "read_at": now - 60, "old": False}]}
            out.append(a if left else {**a, "back_at": now + resets * hour, "handed_to": {"job": "s5", "from": {"agent": agent}, "to": {"agent": "claude"}}})
        return out

    def _tick(self, j: dict) -> dict:
        """A job started here goes on by the clock: work, checks, a review when there is one, done."""
        if j["state"] != "running" or not j["live"]:
            return j
        t, now = self.now() - j["live"], self.now()
        phase = [k for k, at in STEPS if t >= at][-1]
        if phase == "reviews" and not j["reviewer"] or phase == "check" and j["mode"] == "read":
            phase = "done"
        if phase != j["phase"]:
            j["phase"], j["at"], j["check"] = phase, now, "missing" if j["mode"] == "read" else "not_yet" if phase == "does" else "passed" if phase != "check" else j["check"]
        j["step"] = {"does": _w("在看相关的文件，准备动手。", "Reading the files it needs.") if t < 5 else _w("改到一半，在补测试。", "Half way, adding a test."),
                     "check": _w("ccx 在跑测试，不听 AI 自己说。", "ccx runs the tests itself."), "reviews": _w("只看改动的那部分。", "Reads only what changed.")}.get(phase)
        if phase == "done":
            state, proof, why = ("done", "read_only", None) if j["mode"] == "read" else \
                ("done", "checked", _w("另一家审过，通过了；ccx 自己跑的测试也过了。", "Another company reviewed and passed it; the tests ccx ran passed too.")) if j["reviewer"] else \
                ("said_done", "own_word", _w("测试跑过了，但看不出有没有测到改的那几行。", "The tests passed; whether they touch the changed lines is not known."))
            j.update(state=state, proof=proof, proof_why=why, ended=now, usd=round((j["usd"] or 0) + j["expected"] * .9, 2), result=self._result(j))
        return j

    @staticmethod
    def _result(j: dict) -> dict:
        if j["first"]:
            return {"said": _w("（示例）我打算：先看现在的写法，只改用得到的两个文件，补一个测试。", "(Sample) My plan: read the code there is, change only the two files that need it, add a test."), "why_review": "read"}
        if j["mode"] == "read":
            return {"said": _w("（示例）最近的报错都来自同一处，改两行就好。没有动文件。", "(Sample) The errors share one cause, a two-line fix. No file was touched."), "why_review": "read"}
        found = {"reviewer_said": _w("改好以后又看了一遍，可以。", "Looked at again after the fix: fine."),
                 "findings": [{"say": _w("有一处没处理空值。", "An empty value was not handled."), "found_by": j["reviewer"], "must": True, "fixed": "yes"}]} if j["reviewer"] else {}
        return {"said": _w("（示例）按你说的改好了，补了 1 个测试。", "(Sample) Done as you asked, with one new test."), **found, "check_ran": "pytest -q",
                "files": _files(("app/main.py", 23, 6), ("tests/test_main.py", 14, 0))}

    # -- a plan and its start

    def _plan(self, asked: dict) -> dict:
        text, clicked, key, now = asked.get("text"), asked.get("wish") or {}, asked.get("picked"), self.now()
        if clicked and isinstance(clicked, dict) and clicked.get("task") and text is None:
            text = clicked["task"]
        if not isinstance(text, str) or not text.strip() or not isinstance(clicked, dict) or not isinstance(key, (str, type(None))):
            raise BAD
        self._known(clicked)
        if key in [p["id"] for p in PROJECTS]:
            asked = {**asked, "project": key}
            key = None
        try:
            got = hear.understand(text, clicked, key)
        except ValueError:
            raise BAD from None
        in_task = got.get("in_task")
        got = got if got["ask"] else self._no_such_model(got["wish"]) or self._nobody_left(got["wish"])
        wish, project = got["wish"], self._which(text, asked)
        out = {"wish": wish, **({"project": project["id"]} if project else {})}
        ask = self._ask(wish, got["ask"]) if got["ask"] else None if project else self._ask_project()
        if ask:
            return {**out, "ask": {"id": "ask-" + secrets.token_hex(3), "kind": "unclear", **ask}}
        plan = {"id": "plan-" + secrets.token_urlsafe(9), "project": project, "title": wish["task"][:80], "until": now + PLAN_TTL_S}
        who, reviewer, why_review = self._who(wish, project)
        plan |= who
        plan["notes"] += ["names_in_task"] * bool(in_task)
        self.plans = {k: p for k, p in self.plans.items() if p["plan"]["until"] > now}
        while len(self.plans) >= 20:
            del self.plans[next(iter(self.plans))]
        self.plans[plan["id"]] = {"plan": plan, "wish": wish, "asked": text, "reviewer": reviewer, "why_review": why_review}
        return {**out, "plan": plan}

    @staticmethod
    def _no_such_model(wish: dict) -> dict | None:
        """A model that was named is used or asked about, never quietly swapped for another. "pro" is short for "gemini-pro"."""
        for part, k in (("do", "to"), ("review", "reviewer")):
            who = wish.get(k) or {}
            if model := who.get("model"):
                full = next((m[0] for m in MODELS[who["agent"]] if m[0] == model or m[0].endswith("-" + model)), None)
                if not full:
                    return {"wish": {n: v for n, v in wish.items() if n != k}, "ask": {"about": "unknown", "agents": [f"{LABEL[who['agent']]} {model}"], "part": part, "n": "same"}}
                who["model"] = full
        return None

    @staticmethod
    def _nobody_left(wish: dict) -> dict:
        """Nobody named to do it, and the only one who may is to review it, or everyone is ruled out: that is asked, too."""
        may = [a for a in MODELS if a not in wish.get("not_these", [])]
        reviewer = (wish.get("reviewer") or {}).get("agent")
        if wish.get("to") or [a for a in may if a != reviewer]:
            return {"wish": wish, "ask": None}
        if not may:
            return {"wish": wish, "ask": {"about": "nobody", "agents": [], "n": "same"}}
        return {"wish": {k: v for k, v in wish.items() if k != "reviewer"}, "ask": {"about": "same", "agents": [reviewer], "n": "same"}}

    @staticmethod
    def _known(wish: dict) -> None:
        """Only AIs there are."""
        for k in ("to", "reviewer"):
            who = wish.get(k)
            if who is not None and not (isinstance(who, dict) and who.get("agent") in MODELS and isinstance(who.get("model", ""), str)):
                raise BAD
        if not isinstance(wish.get("not_these", []), list) or not isinstance(wish.get("task", ""), str):
            raise BAD

    @staticmethod
    def _which(text: str, asked: dict) -> dict | None:
        """Picked by hand, else named in the text, else the one the page has open."""
        known = {p["id"]: p for p in PROJECTS}
        for k in ("project", "open"):
            if asked.get(k) is not None and (not isinstance(asked[k], str) or asked[k] not in known):
                raise GONE
        named = [p for p in PROJECTS if p["name"].lower() in text.lower()]
        return known[asked["project"]] if asked.get("project") else named[0] if len(named) == 1 else None if named else known.get(asked.get("open"))

    @staticmethod
    def _ask_project() -> dict:
        return {"ask": _w("这是哪个项目的活？", "Which project is this for?"), "options": [{"key": p["id"], "say": p["name"]} for p in PROJECTS]}

    @staticmethod
    def _ask(wish: dict, ask: dict) -> dict:
        zh, en = (sep.join(LABEL.get(a, a) for a in ask["agents"]) for sep in ("、", ", "))
        words = {"several": _w(f"你说了 {zh}，让哪个做？", f"You named {en}. Who should do it?"),
                 "unclear": _w(f"你提到了 {zh}，要{'谁' if len(ask['agents']) > 1 else '它'}做什么？", f"You mentioned {en}. What for?"),
                 "reviewer": _w(f"你点了不止一个来审：{zh}。要哪个？", f"You named more than one reviewer: {en}. Which one?"),
                 "same": _w(f"{zh} 不能审自己写的。换谁审？", f"{en} should not review its own work. Who reviews?"),
                 "unknown": _w(f"{zh} 在这里用不上。换谁？", f"{en} cannot be used here. Who instead?"), "both": _w(f"{zh} 到底用不用？", f"Should {en} be used or not?"),
                 "nobody": _w("你说哪家都不用。那让谁做？", "You ruled out every AI. Who should do it?"),
                 "no_review": _w("「不用审」是说这件活不用审，还是活里的一句话？", "“No review”: is that for this job, or a part of the task?"),
                 "changed": _w(f"你先点了 {zh}，后面像是又改口了。还用吗？", f"You named {en} and then seem to take it back. Still use?"),
                 "who": _w(f"{zh} 只审不做。那谁来做？", f"{en} is only to review. Who does it, then?"),
                 "task": _w("听到了谁来做，还没听到要做什么。要做什么？", "I heard who, but not what. What needs doing?")}
        if ask["about"] == "unclear" and ask.get("part") == "review":
            words["unclear"] = _w(f"不要 {zh} 审。换谁审，还是不另请人审？", f"{en} is not to review. Who does, or no separate review?")
        keys = hear.choices(wish, ask, list(MODELS)) if ask["about"] != "nobody" else [f"{ask['n']}/do:{a}" for a in MODELS if a != (wish.get("reviewer") or {}).get("agent")]

        kept = ask["about"] == "unknown" and wish.get("reviewer" if ask.get("part") == "review" else "to")

        def option(key: str) -> dict:
            what, _, agent = key.partition("/")[2].partition(":")
            agent, _, model = agent.partition("/")
            both = [LABEL[a] for a in agent.split(",")] if "," in agent else []
            who = _w("、".join(both), " and ".join(both)) if both else " ".join(x for x in (LABEL.get(agent, ""), model) if x)
            return {"key": key, "say": {
                "do": _w(f"改让 {who} 做", f"{who} does it instead") if wish.get("to") else _w(f"让 {who} 做", f"{who} does it"),
                "review": _w(f"改让 {who} 审", f"{who} reviews instead") if wish.get("reviewer") else _w(f"让 {who} 审", f"{who} reviews"), "not": _w(f"不用 {who}", f"Leave {who} out"),
                "as_said": _w("没改口，照先前说的", "Yes, as I said first") if ask["about"] == "changed" else _w("只是活里的一句话", "It is only a part of the task"), "any": _w("就按现在的来", "Leave it as it is") if kept else _w("你帮我挑", "Choose for me"),
                "no_review": _w("不另请人审", "No separate review")}[what]}
        return {"ask": words[ask["about"]], "options": [option(k) for k in keys]}

    @staticmethod
    def _who(wish: dict, project: dict) -> tuple[dict, dict | None, str]:
        """What the plan says, and who reviews what is written in the end, and why."""
        task = wish["task"]
        reads = modes.infer_mode(task)[0] == "read"
        size = "big" if len(task) > 90 or any(w in task.lower() for w in BIG) else "small"
        barred = wish.get("not_these", [])
        chosen = (wish.get("reviewer") or {}).get("agent")
        may = [a for a in MODELS if a not in barred]
        free = [a for a in may if a != "antigravity"]                   # its quota is used up
        first = "claude" if reads or size == "small" or wish.get("pace") == "cheap" else "codex"
        able = [a for a in free if a != chosen] or [a for a in may if a != chosen] or [None]
        agent = (wish.get("to") or {}).get("agent") or (first if first in able else able[0])
        names = [m[0] for m in MODELS[agent]]
        model = (wish.get("to") or {}).get("model") or ({"best": "opus", "cheap": "haiku"}.get(wish.get("pace"), names[0]) if agent == "claude" else names[0])
        others = [a for a in free if a != agent]
        reviewer, why_review = (None, "told_not_to") if wish.get("no_review") else (chosen, "named") if chosen else (None, "read") if reads else \
            (None, "small") if size == "small" else (others[0], "big") if others else (None, "none_free")
        reviewer = reviewer and _by(reviewer, (chosen and wish["reviewer"].get("model")) or MODELS[reviewer][0][0])
        first = bool(wish.get("tell_first")) and not reads                # its plan first, as a job that only reads
        cost = next(m for m in MODELS[agent] if m[0] == model)[1 if size == "small" else 2]
        usd = cost * (.4 if reads or first else 1) + (.3 * cost if reviewer and not first else 0)
        notes = [*(["quota_out"] if agent == "antigravity" else []), *(["not_split"] if wish.get("split") else []), *(["says_first"] if first else []),
                 *([] if reads or first or project["git"] else ["copy_first"])]
        return {"mode": "read" if reads or first else "write", "by": _by(agent, model), "why": "named" if wish.get("to") else "read" if reads else size,
                "why_review": "read" if first else why_review, **({"reviewer": reviewer} if reviewer and not first else {}), "cost": {"usd": round(usd, 2)}, "cost_from": "defaults",
                "can_undo": "no" if reads or first else "yes", "notes": notes, "others": [_by(a, MODELS[a][0][0]) for a in others]}, reviewer, why_review

    def _start(self, asked: dict) -> dict:
        kept = self.plans.pop(asked.get("plan"), None) if isinstance(asked.get("plan"), str) else None
        if kept is None or kept["plan"]["until"] <= self.now():
            raise Problem("changed", _w("刚才那份打算放太久了。", "That plan is too old."))
        self.n += 1
        plan, wish, now = kept["plan"], kept["wish"], self.now()
        j = {"id": f"n{self.n}", "project": plan["project"]["id"], "title": plan["title"], "asked": kept["asked"], "state": "running", "phase": "does", "mode": plan["mode"],
             "by": plan["by"], "reviewer": plan.get("reviewer"), "why_review": plan["why_review"], "started": now, "at": now, "ended": None, "usd": None, "expected": plan["cost"]["usd"],
             "step": None, "result": None, "need": None, "taken": None, "live": now, "proof": "not_yet", "check": "missing", "undone": False, "undoable": plan["mode"] == "write",
             "first": "says_first" in plan["notes"], "then": (kept["reviewer"], kept["why_review"])}
        self.jobs.append(j)
        return self._did(_w("开工了。", "Started."), j)

    # -- what the person does to a job

    def _did(self, say: dict, j: dict, did: bool = True, **more) -> dict:
        return {"done": {"did": did, "say": say, "job": self._row(j), **more}}

    def _touch(self, j: dict, **new) -> dict:
        j.update(new, at=self.now())
        return j

    def _allowed(self, asked: dict, action: str) -> dict:
        j = self._tick(self._find(asked.get("job")))
        if not isinstance(asked.get("seen"), str):
            raise BAD
        if asked["seen"] != self._rev(j) or action not in self._row(j)["can"]:
            raise LATE
        return j

    def _stop(self, asked: dict) -> dict:
        given = [k for k in ("job", "project", "all") if asked.get(k)]
        if len(given) != 1:
            raise BAD
        hit = [self._find(asked["job"])] if given == ["job"] else [j for j in self.jobs if (given == ["all"] or j["project"] == asked["project"])]
        hit = [j for j in hit if "stop" in self._row(self._tick(j))["can"]]
        for j in hit:
            self._touch(j, state="stopped", proof="unfinished", proof_why=None, live=None, step=None, held=j["need"], need=None)
        over = [] if hit or given != ["job"] else [{"job": asked["job"], "why": _w("它已经结束了。", "It had ended already.")}]
        return {"stopped": [j["id"] for j in hit], "stopping": [], "failed": over}

    def _accept(self, asked: dict) -> dict:
        j = self._allowed(asked, "accept")
        self._touch(j, taken="no" if asked.get("ok") is not True else "unreviewed" if j["proof"] == "not_reviewed" else "yes")
        return self._did(_w("收下了。", "Accepted.") if j["taken"] != "no" else _w("记下了：这个不要。", "Noted: not taken."), j)

    def _go_on(self, asked: dict) -> dict:
        j = self._allowed(asked, "go_on")
        if j.get("held") and not asked.get("say"):                    # it was waiting for an answer when it was stopped: it waits again
            return self._did(_w("还是要你先回答。", "It still needs your answer first."), self._touch(j, state="blocked", need=j.pop("held")))
        if asked.get("mode") == "write" and j["mode"] == "read":
            reviewer, why = j.get("then") or (None, "small")
            j.update(mode="write", first=False, reviewer=reviewer, why_review=why, undoable=True)
        return self._did(_w("接着做了。", "It goes on."), self._run(j, asked.get("say")))

    def _undo(self, asked: dict) -> dict:
        if asked.get("back") is True:
            return self._did(_w("找回来了。", "It is back."), self._touch(self._allowed(asked, "bring_back"), undone=False))
        j = self._allowed(asked, "undo")
        n, token = len(j["result"].get("files", [])), "c-" + secrets.token_urlsafe(9)
        self.confirms[token] = {"job": j["id"], "asked": None, "until": self.now() + 120, "seen": self._rev(j),
                                "say": _w(f"撤回这件活：{n} 个文件回到开工前的样子。会先存一份，能找回来。", f"Undo this job: {n} file(s) go back to how they were. A copy is kept, so it can be brought back.")}
        return self._did(_w("要先确认是你本人。", "It has to be you."), j, did=False, confirm=self._confirming(token, "yours"))

    def _confirming(self, token: str, state: str) -> dict:
        c = self.confirms[token]
        return {"token": token, "kind": "person", "state": state, "say": c["say"], "until": c["until"]}

    def _confirm(self, asked: dict) -> dict:
        """Made up: two seconds after it was asked for, the check on the person has passed."""
        token = asked.get("token")
        c = self.confirms.get(token) if isinstance(token, str) else None
        if not c:
            raise GONE
        j, now = self._find(c["job"]), self.now()
        if now > c["until"] or c["seen"] != self._rev(j):
            return self._did(_w("什么都没做。", "Nothing was done."), j, did=False, confirm=self._confirming(token, "too_late"))
        c["asked"] = c["asked"] or now
        if now - c["asked"] < 2:
            return self._did(_w("（示例）假装电脑正在核对是不是你。", "(Sample) Pretending that the computer checks that it is you."), j, did=False, confirm=self._confirming(token, "asked"))
        del self.confirms[token]
        return self._did(_w("撤回了。", "Undone."), self._touch(j, undone=True))

    def _answer(self, asked: dict) -> dict:
        j = next((j for j in self.jobs if j["need"] and j["need"]["id"] == asked.get("need")), None)
        if not j:
            raise LATE
        if asked.get("option") not in ([o["key"] for o in j["need"]["options"]] if not asked.get("say") else [None]):
            raise BAD
        return self._did(_w("它接着做了。", "It goes on."), self._run(j))

    def _run(self, j: dict, say: str | None = None) -> dict:
        j.setdefault("expected", .1)
        j.setdefault("first", False)
        if say:
            j["asked"] = say
        return self._touch(j, state="running", phase="does", live=self.now(), need=None, held=None, result=None, taken=None, undone=False, ended=None, proof="not_yet", proof_why=None, owed=None)


def _said(value, lang: str):
    """The same, each text with two languages in the one asked for."""
    if isinstance(value, dict):
        return value[lang] if value.keys() == {"zh", "en"} else {k: _said(v, lang) for k, v in value.items() if v is not None}
    return [_said(v, lang) for v in value] if isinstance(value, list) else value
