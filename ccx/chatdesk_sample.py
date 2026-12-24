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
STRONGEST = {"small": .28, "big": 1.4}
STEPS = (("does", 0), ("check", 9), ("reviews", 13), ("done", 21))       # seconds after the start
PLAN_TTL_S, KEEP = 900, 200
SHORT = 14                   # a "split it" for a task of fewer characters gets the honest answer: not worth it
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
    base = {"project": "p-shop", "mode": "write", "state": "done", "phase": None, "reviewer": None, "asked": None, "heard": None, "step": None,
            "need": None, "usd": None, "live": None, "taken": None, "undone": False, "undoable": True, "proof": "not yet", "ended": None}
    return [{**base, **j} for j in (
        {"id": "s1", "title": _w("加折扣码功能", "Add discount codes"), "state": "blocked", "proof": "unfinished", "by": _by("codex", "gpt-6.3-astra"),
         "reviewer": _by("claude", "sonnet"), "started": now - 14 * m, "at": now - 3 * m, "usd": .31, "need": {**_question(), "since": now - 3 * m},
         "heard": _w("结账时能输折扣码，过期的不能用。", "a code can be typed at checkout, expired ones are refused.")},
        {"id": "s2", "title": _w("登录页加「记住我」", "“Remember me” on the login page"), "state": "running", "phase": "does",
         "by": _by("claude", "sonnet"), "started": now - 4 * m, "at": now - 20, "usd": .07,
         "heard": _w("勾上以后 30 天不用再登录。", "ticked, no new login for 30 days."),
         "step": _w("刚跑完登录的测试，正在改页面。", "Just ran the login tests, now changing the page.")},
        {"id": "s3", "title": _w("换新的汇率接口", "Move to the new exchange-rate API"), "state": "running", "phase": "reviews",
         "by": _by("codex", "gpt-6.3-astra"), "reviewer": _by("claude", "sonnet"), "started": now - 26 * m, "at": now - 50, "usd": .48,
         "heard": _w("旧接口月底停用，换成新的，金额不能算错。", "the old API ends this month; amounts must stay right."),
         "step": _w("在看四舍五入那几行。", "Looking at the lines that round amounts.")},
        {"id": "s4", "title": _w("修折扣码为空时的报错", "Fix the error on an empty discount code"), "by": _by("codex", "gpt-6.3-astra"),
         "started": now - 71 * m, "at": now - 62 * m, "ended": now - 62 * m, "usd": .11, "proof": "checked",
         "proof_why": _w("ccx 自己跑了测试，测到了改的那几行，通过了。", "ccx ran the tests itself; they touch the changed lines and passed."),
         "heard": _w("没填折扣码就跳过，不再报错。", "skip it when no code was typed, no error."),
         "result": {"did": [_w("没填折扣码时直接跳过，不再去算过期时间。", "With no code, the expiry is no longer looked up.")],
                    "because": _w("原来的写法默认一定有折扣码。", "The old code assumed there always was one."), "why_review": "small",
                    "check_ran": "pytest tests/test_checkout.py", "files": _files(("checkout.py", 4, 1), ("tests/test_checkout.py", 12, 0))}},
        {"id": "s5", "project": "p-docs", "title": _w("重写安装说明第一页", "Rewrite the first install page"), "state": "not reviewed yet",
         "by": _by("claude", "sonnet"), "started": now - 160 * m, "at": now - 140 * m, "ended": now - 140 * m, "usd": .22, "proof": "not reviewed",
         "proof_why": _w("能审它的两家现在都没空。有空了会自动补审。", "Neither AI that could review it is free. The review follows by itself."),
         "moved": {"from": "antigravity", "to": "claude"},
         "heard": _w("新手照着做，五分钟能装好。", "a beginner can follow it and be ready in five minutes."),
         "result": {"did": [_w("第一页改成三步，补上了 Windows 的做法。", "The first page is now three steps and covers Windows.")],
                    "because": _w("原来的步骤漏了 Windows。", "The old steps left Windows out."), "why_review": "none free",
                    "files": _files(("install.md", 41, 67))}},
        {"id": "s6", "title": _w("首页图片压小", "Smaller images on the home page"), "by": _by("claude", "haiku"),
         "started": now - 300 * m, "at": now - 290 * m, "ended": now - 290 * m, "usd": .03, "taken": "yes", "proof": "own word",
         "proof_why": _w("它说做完了，没有检查真的查到它改的地方。", "It says it is finished; no check looked at what it changed."),
         "heard": _w("图片变小，看着不能变糊。", "smaller files that still look sharp."),
         "result": {"did": [_w("6 张图从 4.1 MB 压到 0.9 MB。", "Six images went from 4.1 MB to 0.9 MB.")], "why_review": "small",
                    "files": _files(("img/hero.webp", 0, 0))}},
    )]


class Problem(Exception):
    def __init__(self, code: str, say: dict):
        super().__init__(code)
        self.code, self.say = code, say


GONE = Problem("not found", _w("它已经不在了。", "It is no longer there."))
LATE = Problem("changed", _w("你看过之后它又变了，请再看一眼。", "It has gone on since you looked. Look again."))
BAD = Problem("bad request", _w("请求写得不对。", "The request is not written right."))


class Sample:
    def __init__(self, now=time.time):
        self.now, self.n = now, 0
        self.jobs = _seed(now())
        self.plans: dict[str, dict] = {}
        self.confirms: dict[str, dict] = {}
        self.answered: dict[str, dict] = {}          # request_id -> what was answered: the same wish is not done twice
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
                    if rid in self.answered:
                        out = {**self.answered[rid], "again": True}
                    else:
                        out = getattr(self, "_" + name)(asked)
                        if rid:
                            self.answered[rid] = out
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
        order = ["needs you", "doing", "reviewing", "ended"]
        rows = sorted(map(self._row, self.jobs), key=lambda r: (order.index(r["lane"]), "taken" in r or "undone" in r, -r["changed_at"]))
        last = {p["id"]: max((j["at"] for j in self.jobs if j["project"] == p["id"]), default=0) for p in PROJECTS}
        spent = {a: round(sum(j["usd"] or 0 for j in self.jobs if j["by"]["agent"] == a), 2) for a in MODELS}
        total = round(sum(spent.values()), 2)
        out = {"projects": [{**p, "last_at": last[p["id"]]} if last[p["id"]] else p for p in sorted(PROJECTS, key=lambda p: -last[p["id"]])],
               "agents": self._agents(rows), "jobs": rows[:limit], "needs": [self._need(j) for j in self.jobs if j["need"]],
               "spend": {"day": time.strftime("%Y-%m-%d", time.localtime(self.now())), "spent": {"usd": total}, "cap": 10.0, "left": round(10 - total, 2),
                         "job_cap": 2.0, "by_agent": [{"agent": a, "spent": {"usd": v}} for a, v in spent.items() if v]}}
        if only is not None:
            out = {k: v for k, v in out.items() if k in only}
        if "jobs" in out:
            out["counts"] = {k.replace(" ", "_"): sum(r["lane"] == k for r in rows) for k in order}
            if len(rows) > limit:
                out["more"] = str(limit)
        return {**out, "upto": str(self.news)}

    def _job(self, asked: dict) -> dict:
        j = self._tick(self._find(asked.get("id")))
        r = j.get("result") or {}
        out = {"job": self._row(j), "asked": j["asked"] or j["title"], "files": r.get("files", []), "files_from": "record", "findings": r.get("findings", []),
               "steps": [], "views": [], "sessions": [{"agent": j["by"]["agent"], "id": f"3f2a-{j['id']}", "open": f"{j['by']['agent']} --resume 3f2a-{j['id']}"}],
               **{k: r[k] for k in ("did", "because", "check_ran", "reviewer_said") if r.get(k)}}
        if j["heard"]:
            out["heard"] = {"say": j["heard"]}
        out["why_review"] = r.get("why_review") or j.get("why_review", "small")
        return out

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
            sign = (self._rev(j), str(j["step"]), str(j["heard"]), j["at"])
            if self.seen.get(j["id"], (0, None))[1] != sign:
                self.news += 1
                self.seen[j["id"]] = (self.news, sign)

    @staticmethod
    def _rev(j: dict) -> str:
        """Changes with what there is to accept, and not with time or cost."""
        return "-".join(str(x) for x in ("r", j["state"], j["phase"], j["taken"], j["undone"], j["ended"], (j["need"] or {}).get("id")) if x).replace(" ", "_")

    def _find(self, job_id) -> dict:
        for j in self.jobs:
            if j["id"] == job_id:
                return j
        raise GONE

    @staticmethod
    def _lane(j: dict) -> str:
        return "needs you" if j["need"] else "reviewing" if j["state"] == "not reviewed yet" and not (j["taken"] or j["undone"]) or (j["state"] == "running" and j["phase"] == "reviews") \
            else "doing" if j["state"] == "running" else "ended"

    def _row(self, j: dict) -> dict:
        can = ["answer", "stop"] if j["need"] else ["stop"] if j["state"] == "running" else ["go_on"] if j["state"] == "stopped" else \
            ["go_on", "bring back"] if j["undone"] else [*([] if j["taken"] else ["accept"]), "go_on", *(["undo"] if j["undoable"] else [])]
        row = {"id": j["id"], "rev": self._rev(j), "project": j["project"], "title": j["title"], "state": j["state"], "lane": self._lane(j), "proof": j["proof"], "by": j["by"], "asked_by": "user",
               "mode": j["mode"], "check": "passed" if j["proof"] == "checked" else "missing", "review": "owed" if j["proof"] == "not reviewed" else "skipped",
               "spent": {} if j["usd"] is None else {"usd": j["usd"]}, "changed_at": j["at"], "started_at": j["started"], "can": can}
        for k in ("reviewer", "step", "proof_why", "taken", "undone"):
            if j.get(k):
                row[k] = j[k]
        if j["need"]:
            row["need"] = j["need"]["id"]
        if j.get("moved"):
            row["moved"] = {k: {"agent": a} for k, a in j["moved"].items()}
        return row

    @staticmethod
    def _need(j: dict) -> dict:
        return {**j["need"], "project": j["project"], "job": j["id"]}

    def _agents(self, rows: list[dict]) -> list[dict]:
        now, hour, out = self.now(), 3600, []
        for agent, left, week, resets in (("claude", 64, 71, 2.2), ("codex", 31, 55, 1.4), ("antigravity", 0, 20, 3.6)):
            doing = [{"job": r["id"], "title": r["title"], "part": "reviews" if r["lane"] == "reviewing" else "does"} for r in rows if r["state"] == "running" and
                     (r["by"]["agent"] == agent if r["lane"] == "doing" else r.get("reviewer", {}).get("agent") == agent)]
            a = {"agent": agent, "name": LABEL[agent], "installed": True, "signed_in": "yes", "usable": "yes" if left else "no", "last": False, "why": "",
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
        if phase == "reviews" and not j["reviewer"]:
            phase = "done"
        if phase != j["phase"]:
            j["phase"], j["at"] = phase, now
        if t >= 2 and not j["heard"]:
            words = j["task"][:60]
            j["heard"] = _w(f"{words}。做到测试通过、你能直接用为止。", f"{words}. Finished when the tests pass and you can use it.")
        j["step"] = {"does": _w("在看相关的文件，准备动手。", "Reading the files it needs.") if t < 5 else _w("改到一半，在补测试。", "Half way, adding a test."),
                     "check": _w("ccx 在跑测试，不听 AI 自己说。", "ccx runs the tests itself."), "reviews": _w("只看改动的那部分。", "Reads only what changed.")}.get(phase)
        if phase == "done":
            j.update(state="done", ended=now, usd=round((j["usd"] or 0) + j["expected"] * .9, 2), result=self._result(j), proof="read only" if j["mode"] == "read" else "checked",
                     proof_why=None if j["mode"] == "read" else _w("ccx 自己跑了测试，测到了改的那几行，通过了。", "ccx ran the tests itself; they touch the changed lines and passed."))
        return j

    @staticmethod
    def _result(j: dict) -> dict:
        if j["mode"] == "read":
            return {"did": [_w("（示例）最近的报错都来自同一处，改两行就好。没有动文件。", "(Sample) The errors share one cause, a two-line fix. No file was touched.")], "why_review": "read"}
        said = _w("查出 1 处没处理空值，已经改好，又看了一遍。", "Found one missing check for an empty value; fixed and looked at again.") if j["reviewer"] else None
        return {"did": [_w("（示例）按你说的改好了，补了 1 个测试。", "(Sample) Done as you asked, with one new test.")], "because": _w("只动了用得到的地方。", "Only the places that needed it were touched."),
                "reviewer_said": said, "why_review": j.get("why_review", "small"), "check_ran": "pytest -q", "files": _files(("app/main.py", 23, 6), ("tests/test_main.py", 14, 0))}

    # -- a plan and its start

    def _plan(self, asked: dict) -> dict:
        text, clicked, key, now = asked.get("text"), asked.get("wish") or {}, asked.get("picked"), self.now()
        if not isinstance(text, str) or not text.strip() or not isinstance(clicked, dict) or not isinstance(key, (str, type(None))):
            raise BAD
        self._known(clicked)
        if key in [p["id"] for p in PROJECTS]:
            asked = {**asked, "project": key}
        elif key:
            try:
                clicked = hear.pick(clicked, key)
            except ValueError:
                raise BAD from None
        got = hear.understand(text, clicked) if clicked.get("task") or not key else {"wish": clicked, "ask": {"about": "task", "agents": []}}
        wish, project = got["wish"], self._which(text, asked)
        out = {"wish": wish, **({"project": project["id"]} if project else {})}
        ask = self._ask(wish, got["ask"]) if got["ask"] else None if project else self._ask_project()
        if ask:
            return {**out, "ask": {"id": "ask-" + secrets.token_hex(3), "kind": "unclear", **ask}}
        plan = {"id": "plan-" + secrets.token_urlsafe(9), "project": project, "title": wish["task"][:80], "until": now + PLAN_TTL_S, **self._who(wish, project)}
        self.plans = {k: p for k, p in self.plans.items() if p["plan"]["until"] > now}
        while len(self.plans) >= 20:
            del self.plans[next(iter(self.plans))]
        self.plans[plan["id"]] = {"plan": plan, "wish": wish, "asked": text}
        return {**out, "plan": plan}

    @staticmethod
    def _known(wish: dict) -> None:
        """Only AIs and models there are."""
        for k in ("to", "reviewer"):
            who = wish.get(k)
            if who is not None and not (isinstance(who, dict) and who.get("agent") in MODELS and who.get("model") in (None, *(m[0] for m in MODELS[who["agent"]]))):
                raise BAD
        if any(not isinstance(wish.get(k, []), list) for k in ("not_these", "with")) or not isinstance(wish.get("task", ""), str):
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
        words = {"several": _w(f"你说了 {zh}，让哪个做？", f"You named {en}. Who should do it?"), "unclear": _w(f"你提到了 {zh}，让谁做什么？" if len(ask["agents"]) > 1 else f"你提到了 {zh}，要它做什么？", f"You mentioned {en}. What is it for?"),
                 "reviewer": _w(f"你点了不止一个来审：{zh}。要哪个？", f"You named more than one reviewer: {en}. Which one?"),
                 "same": _w(f"{zh} 不能审自己写的。换谁审？", f"{en} should not review its own work. Who reviews?"),
                 "unknown": _w(f"这里没接 {zh}。换谁？", f"{en} is not connected here. Who instead?"), "both": _w(f"{zh} 到底用不用？", f"Should {en} be used or not?"),
                 "task": _w("听到了谁来做，还没听到要做什么。要做什么？", "I heard who, but not what. What needs doing?")}

        def option(key: str) -> dict:
            what, _, agent = key.partition(":")
            who = LABEL.get(agent, "")
            return {"key": key, "say": {
                "do": _w(f"让 {who} 做", f"{who} does it"), "review": _w(f"让 {who} 审", f"{who} reviews"), "split": _w("几家分工做", "Split it between them"),
                "as_said": _w("只是说到它，不是派给它", "It is only part of the task"), "any": _w("你帮我挑", "Choose for me"), "no_review": _w("不另请人审", "No separate review")}[what]}
        return {"ask": words[ask["about"]], "options": [option(k) for k in hear.choices(wish, ask, list(MODELS))]}

    @staticmethod
    def _who(wish: dict, project: dict) -> dict:
        task = wish["task"]
        reads = modes.infer_mode(task)[0] == "read"
        size = "big" if len(task) > 90 or any(w in task.lower() for w in BIG) else "small"
        barred = wish.get("not_these", [])
        free = [a for a in MODELS if a not in barred and a != "antigravity"] or [a for a in MODELS if a not in barred] or list(MODELS)
        chosen = (wish.get("reviewer") or {}).get("agent")
        first = "claude" if reads or size == "small" or wish.get("pace") == "cheap" else "codex"
        able = [a for a in free if a != chosen] or free
        agent = (wish.get("to") or {}).get("agent") or (first if first in able else able[0])
        names = [m[0] for m in MODELS[agent]]
        model = (wish.get("to") or {}).get("model") or ({"best": "opus", "cheap": "haiku"}.get(wish.get("pace"), names[0]) if agent == "claude" else names[0])
        others = [a for a in free if a != agent]
        reviewer, why_review = (None, "told not to") if wish.get("no_review") else (chosen, "named") if chosen else (None, "read") if reads else \
            (None, "small") if size == "small" else (others[0], "big") if others else (None, "none free")
        notes = ["quota out"] if agent == "antigravity" else []
        split = bool(wish.get("split")) and not reads
        if split and (size == "small" or len(task) < SHORT) and not wish.get("insist"):
            split, notes = False, [*notes, "not worth splitting"]
        cost = next(m for m in MODELS[agent] if m[0] == model)[1 if size == "small" else 2]
        usd = cost * (.4 if reads else 1) + (.3 * cost if reviewer else 0) + (.05 if split else 0)
        two = [w["agent"] for w in wish.get("with", [])][:2] or [agent, (others or [agent])[0]]
        pieces = [] if not split else [
            {"key": "a", "title": _w("接口和数据", "API and data"), "by": _by(two[0], MODELS[two[0]][0][0]), "may_touch": ["app/api"], "must_not_touch": ["web"], "done_when": _w("接口测试通过", "the API tests pass"), "after": []},
            {"key": "b", "title": _w("页面", "The page"), "by": _by(two[-1], MODELS[two[-1]][0][0]), "may_touch": ["web"], "must_not_touch": ["app/api"], "done_when": _w("点一遍能用", "works when clicked through"), "after": []}]
        return {"mode": "read" if reads else "write", "by": _by(agent, model), "why": "named" if wish.get("to") else "read" if reads else size, "why_review": why_review,
                **({"reviewer": _by(reviewer, MODELS[reviewer][0][0])} if reviewer else {}), "pieces": pieces,
                "why_split": _w("两块互不相干", "two parts that share no file") if split else _w("一小块活", "one small job"),
                "cost": {"usd": round(usd, 2)}, "strongest": {"usd": round(STRONGEST[size] * (.4 if reads else 1), 2)}, "cost_from": "defaults", "can_undo": "no" if reads else "yes",
                "notes": [*notes, *([] if reads or project["git"] else ["copy first"])], "others": [_by(a, MODELS[a][0][0]) for a in others]}

    def _start(self, asked: dict) -> dict:
        kept = self.plans.pop(asked.get("plan"), None) if isinstance(asked.get("plan"), str) else None
        if kept is None or kept["plan"]["until"] <= self.now():
            raise Problem("changed", _w("刚才那份打算放太久了。", "That plan is too old."))
        self.n += 1
        plan, wish, now = kept["plan"], kept["wish"], self.now()
        j = {"id": f"n{self.n}", "project": plan["project"]["id"], "title": plan["title"], "task": wish["task"], "asked": kept["asked"], "state": "running", "phase": "does", "mode": plan["mode"],
             "by": plan["by"], "reviewer": plan.get("reviewer"), "why_review": plan["why_review"], "started": now, "at": now, "ended": None, "usd": None, "expected": plan["cost"]["usd"], "heard": None,
             "step": None, "result": None, "need": None, "taken": None, "live": now, "proof": "not yet", "undone": False, "undoable": plan["can_undo"] == "yes"}
        if wish.get("tell_first"):
            j.update(state="needs the person", phase=None, live=None, need=self._tells(j, now))
        self.jobs.append(j)
        return self._did(_w("开工了。", "Started."), j)

    @staticmethod
    def _tells(j: dict, now: float) -> dict:
        return {"id": "n-" + j["id"], "kind": "told", "since": now,
                "ask": _w("它打算：先看现在的写法，只改用得到的两个文件，补一个测试。这样做行吗？", "Its plan: read the code there is, change only the two files that need it, add a test. Go ahead?"),
                "options": [{"key": "go", "say": _w("行，开工", "Yes, go"), "means": _w("照这样做", "it does that"), "recommended": True}],
                "meanwhile": _w("它不动文件。", "it touches no file.")}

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
        hit = [self._find(asked["job"])] if given == ["job"] else [j for j in self.jobs if j["state"] == "running" and (given == ["all"] or j["project"] == asked["project"])]
        hit = [j for j in hit if "stop" in self._row(self._tick(j))["can"]]
        for j in hit:
            self._touch(j, state="stopped", live=None, step=None, held=j["need"], need=None)
        return {"stopped": [j["id"] for j in hit], "stopping": [], "failed": []}

    def _accept(self, asked: dict) -> dict:
        j = self._allowed(asked, "accept")
        self._touch(j, taken="no" if asked.get("ok") is not True else "unreviewed" if j["proof"] == "not reviewed" else "yes")
        return self._did(_w("收下了。", "Accepted."), j)

    def _go_on(self, asked: dict) -> dict:
        j = self._allowed(asked, "go_on")
        if j.get("held") and not asked.get("say"):                    # it was waiting for an answer when it was stopped: it waits again
            return self._did(_w("还是要你先回答。", "It still needs your answer first."), self._touch(j, state="needs the person" if j["held"]["kind"] == "told" else "blocked", need=j.pop("held")))
        return self._did(_w("接着做了。", "It goes on."), self._run(j, asked.get("say")))

    def _undo(self, asked: dict) -> dict:
        if asked.get("back") is True:
            return self._did(_w("找回来了。", "It is back."), self._touch(self._allowed(asked, "bring back"), undone=False))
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
            return self._did(_w("什么都没做。", "Nothing was done."), j, did=False, confirm=self._confirming(token, "too late"))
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
        j.setdefault("task", j["title"] if isinstance(j["title"], str) else None)
        if say:
            j["asked"] = say
        return self._touch(j, state="running", phase="does", live=self.now(), need=None, held=None, result=None, taken=None, undone=False, ended=None, proof="not yet", proof_why=None,
                           heard=None if say and j["task"] else j["heard"])


def _said(value, lang: str):
    """The same, each text with two languages in the one asked for."""
    if isinstance(value, dict):
        return value[lang] if value.keys() == {"zh", "en"} else {k: _said(v, lang) for k, v in value.items() if v is not None}
    return [_said(v, lang) for v in value] if isinstance(value, list) else value
