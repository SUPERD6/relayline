"""Made-up projects, AIs and jobs for `ccx ui --chat --demo`: the page's whole life without an AI, a login or a cost.
It lives in memory and ends with the page. The shapes are the ones a real source answers (docs/chat-page.md); the rules
that pick who does what here are for the show only. A text with two languages is {"zh": ..., "en": ...}."""
from __future__ import annotations

import threading
import time

from . import modes


def _w(zh: str, en: str) -> dict:
    return {"zh": zh, "en": en}


# agent, model, what one job of size small / big costs, made up
MODELS = {"claude": [("sonnet", .12, .62), ("opus", .28, 1.4), ("haiku", .04, .2)],
          "codex": [("gpt-6.3-astra", .1, .55)],
          "antigravity": [("gemini-pro", .09, .5)]}
STRONGEST = {"small": .28, "big": 1.4}
STEPS = (("doing", 0), ("checking", 9), ("reviewing", 13), ("done", 21))       # seconds after the start
SHORT = 14                   # a "split it" for a task of fewer characters gets the honest answer: not worth it
PROJECTS = [{"id": "shop-api", "name": "shop-api", "git": True}, {"id": "docs-site", "name": "docs-site", "git": True},
            {"id": "photos", "name": "photos", "git": False}]
BIG = ("重构", "支付", "付款", "迁移", "数据库", "登录", "结算", "整个", "refactor", "payment", "migrat", "database", "login", "checkout", "whole")
HEARD = _w("{t}。做到测试通过、你能直接用为止。", "{t}. Finished when the tests pass and you can use it.")


def _files(*rows) -> list[dict]:
    return [{"path": p, "added": a, "removed": r} for p, a, r in rows]


def _seed(now: float) -> list[dict]:
    m = 60
    base = {"project": "shop-api", "reviewer": None, "said": None, "heard": None, "step": None, "result": None, "needs": None,
            "usd": None, "live": None, "closed": None}
    return [{**base, **j} for j in (
        {"id": "s1", "title": _w("加折扣码功能", "Add discount codes"), "state": "needs the person", "by": ["codex", "gpt-6.3-astra"],
         "reviewer": "claude", "started": now - 14 * m, "at": now - 3 * m, "usd": .31,
         "heard": _w("结账时能输折扣码，过期的不能用。", "a code can be typed at checkout, expired ones are refused."),
         "needs": {"question": _w("折扣码过期按哪个时区算？", "Which time zone decides when a code expires?"),
                   "options": [_w("店铺当地时间", "The shop's local time"), _w("统一用 UTC", "UTC everywhere")], "recommended": 0,
                   "meanwhile": _w("先按店铺当地时间写着，你选了别的再改。", "It goes on with the shop's local time and changes it if you choose otherwise.")}},
        {"id": "s2", "title": _w("登录页加「记住我」", "“Remember me” on the login page"), "state": "running", "phase": "doing",
         "by": ["claude", "sonnet"], "started": now - 4 * m, "at": now - 20, "usd": .07,
         "heard": _w("勾上以后 30 天不用再登录。", "ticked, no new login for 30 days."),
         "step": _w("刚跑完登录的测试，正在改页面。", "Just ran the login tests, now changing the page.")},
        {"id": "s3", "title": _w("换新的汇率接口", "Move to the new exchange-rate API"), "state": "running", "phase": "reviewing",
         "by": ["codex", "gpt-6.3-astra"], "reviewer": "claude", "started": now - 26 * m, "at": now - 50, "usd": .48,
         "heard": _w("旧接口月底停用，换成新的，金额不能算错。", "the old API ends this month; amounts must stay right."),
         "step": _w("在看四舍五入那几行。", "Looking at the lines that round amounts.")},
        {"id": "s4", "title": _w("修折扣码为空时的报错", "Fix the error on an empty discount code"), "state": "done", "by": ["codex", "gpt-6.3-astra"],
         "started": now - 71 * m, "at": now - 62 * m, "usd": .11,
         "heard": _w("没填折扣码就跳过，不再报错。", "skip it when no code was typed, no error."),
         "result": {"did": [_w("没填折扣码时直接跳过，不再去算过期时间。", "With no code, the expiry is no longer looked up.")],
                    "why": _w("原来的写法默认一定有折扣码。", "The old code assumed there always was one."),
                    "review": None, "review_why": "small", "proof": "checked", "check": "pytest tests/test_checkout.py",
                    "files": _files(("checkout.py", 4, 1), ("tests/test_checkout.py", 12, 0)), "undo": True}},
        {"id": "s5", "project": "docs-site", "title": _w("重写安装说明第一页", "Rewrite the first install page"), "state": "done",
         "by": ["claude", "sonnet"], "moved_from": "antigravity", "started": now - 160 * m, "at": now - 140 * m, "usd": .22,
         "heard": _w("新手照着做，五分钟能装好。", "a beginner can follow it and be ready in five minutes."),
         "result": {"did": [_w("第一页改成三步，补上了 Windows 的做法。", "The first page is now three steps and covers Windows.")],
                    "why": _w("原来的步骤漏了 Windows。", "The old steps left Windows out."),
                    "review": None, "review_why": "none_free", "proof": "not_reviewed", "check": None,
                    "files": _files(("install.md", 41, 67),), "undo": True}},
        {"id": "s6", "title": _w("首页图片压小", "Smaller images on the home page"), "state": "done", "by": ["claude", "haiku"],
         "started": now - 300 * m, "at": now - 290 * m, "usd": .03, "closed": "accepted",
         "heard": _w("图片变小，看着不能变糊。", "smaller files that still look sharp."),
         "result": {"did": [_w("6 张图从 4.1 MB 压到 0.9 MB。", "Six images went from 4.1 MB to 0.9 MB.")], "why": None,
                    "review": None, "review_why": "small", "proof": "said", "check": None,
                    "files": _files(("img/hero.webp", 0, 0),), "undo": True}},
    )]


class Sample:
    made_up = True

    def __init__(self, now=time.time):
        self.now, self.lock, self.n = now, threading.RLock(), 0
        self.jobs = _seed(now())

    # -- reading

    def overview(self) -> dict:
        with self.lock:
            rows = [self._row(self._tick(j)) for j in self.jobs]
        order = {"needs": 0, "doing": 1, "reviewing": 2, "done": 3}
        rows.sort(key=lambda r: (order[r["group"]], bool(r["closed"]), -r["at"]))
        return {"made_up": True, "now": self.now(), "projects": PROJECTS, "last_project": "shop-api", "agents": self._agents(rows),
                "models": {a: [m[0] for m in ms] for a, ms in MODELS.items()}, "jobs": rows,
                "person_check": "not_built"}

    def job(self, job_id: str) -> dict:
        with self.lock:
            j = self._tick(self._find(job_id))
            return {**self._row(j), **{k: j[k] for k in ("said", "heard", "needs", "result")}, "plan": j.get("plan"),
                    "talk": [{"who": j["by"][0], "command": f"{j['by'][0]} --resume 3f2a-{j['id']}"}]}

    def _find(self, job_id) -> dict:
        for j in self.jobs:
            if j["id"] == job_id:
                return j
        raise LookupError("no such job")

    def _row(self, j: dict) -> dict:
        group = "needs" if j["state"] == "needs the person" else "done" if j["state"] != "running" else \
            "reviewing" if j.get("phase") == "reviewing" else "doing"
        return {**{k: j.get(k) for k in ("id", "title", "project", "state", "phase", "by", "reviewer", "started", "at", "usd",
                                         "step", "closed", "moved_from")}, "group": group,
                "waits_for": (j["needs"] or {}).get("question"), "proof": (j["result"] or {}).get("proof")}

    def _agents(self, rows: list[dict]) -> list[dict]:
        now, hour = self.now(), 3600
        out = []
        for agent, left, week, resets in (("claude", .64, .71, 2.2), ("codex", .31, .55, 1.4), ("antigravity", 0, .2, 3.6)):
            busy = [{"id": r["id"], "title": r["title"], "part": "review" if r["group"] == "reviewing" else "do"} for r in rows
                    if (r["group"] == "doing" and r["by"][0] == agent) or (r["group"] == "reviewing" and r["reviewer"] == agent)]
            out.append({"agent": agent, "busy": busy, "state": "ok" if left else "out", "handed_to": None if left else "claude",
                        "windows": [{"minutes": 300, "left": left, "resets_at": now + resets * hour},
                                    {"minutes": 10080, "left": week, "resets_at": now + 74 * hour}]})
        return out

    def _tick(self, j: dict) -> dict:
        """A job started here goes on by the clock: work, checks, a review when there is one, done."""
        if j["state"] != "running" or not j["live"]:
            return j
        t = self.now() - j["live"]
        phase = [k for k, at in STEPS if t >= at][-1]
        if phase == "reviewing" and not j["reviewer"]:
            phase = "done"
        j["phase"] = phase
        j["heard"] = j["heard"] or ({k: v.format(t=j["task"][:60]) for k, v in HEARD.items()} if t >= 2 else None)
        j["step"] = {"doing": _w("在看相关的文件，准备动手。", "Reading the files it needs.") if t < 5 else
                     _w("改到一半，在补测试。", "Half way, adding a test."),
                     "checking": _w("ccx 在跑测试，不听 AI 自己说。", "ccx runs the tests itself."),
                     "reviewing": _w("只看改动的那部分。", "Reads only what changed.")}.get(phase)
        if phase == "done":
            reads = j["plan"]["reads"]
            j.update(state="done", at=self.now(), usd=round(j["plan"]["usd"] * .9, 2), result=self._result(j, reads))
        return j

    @staticmethod
    def _result(j: dict, reads: bool) -> dict:
        if reads:
            return {"did": [_w("（示例）最近的报错都来自同一处，改两行就好。没有动文件。", "(Sample) The errors share one cause, a two-line fix. No file was touched.")],
                    "why": None, "review": None, "review_why": "read", "proof": None, "check": None, "files": [], "undo": False}
        reviewer = j["reviewer"]
        return {"did": [_w("（示例）按你说的改好了，补了 1 个测试。", "(Sample) Done as you asked, with one new test.")],
                "why": _w("只动了用得到的地方。", "Only the places that needed it were touched."),
                "review": {"by": reviewer, "said": _w("查出 1 处没处理空值，已经改好，又看了一遍。", "Found one missing check for an empty value; fixed and looked at again.")} if reviewer else None,
                "review_why": None if reviewer else j["plan"]["review_why"], "proof": "checked", "check": "pytest -q",
                "files": _files(("app/main.py", 23, 6), ("tests/test_main.py", 14, 0)), "undo": j["plan"]["undo"]}

    # -- a plan and its start

    def plan(self, text: str, project: str | None, want: dict) -> dict:
        known = {p["id"]: p for p in PROJECTS}
        if project not in known:
            return {"kind": "ask", "about": "project", "agents": [], "projects": [p["id"] for p in PROJECTS][:2], "said": text}
        reads = modes.infer_mode(text)[0] == "read"
        size = "big" if len(text) > 90 or any(w in text.lower() for w in BIG) else "small"
        free = [a for a in MODELS if a not in want["not"] and a != "antigravity"] or list(MODELS)
        first = "claude" if reads or size == "small" or want["pace"] == "cheap" else "codex"
        agent = want["to"] or (first if first in free else free[0])
        if agent not in MODELS:
            return {"kind": "ask", "about": "unknown", "agents": [agent], "said": text}
        names = [m[0] for m in MODELS[agent]]
        model = want["model"] if want["model"] in names else "opus" if agent == "claude" and want["pace"] == "best" else \
            "haiku" if agent == "claude" and want["pace"] == "cheap" else names[0]
        notes = ["quota_out"] if agent == "antigravity" else []
        others = [a for a in free if a != agent]
        reviewer, review_why = None, "read" if reads else "small"
        if want["reviewer"] == "none":
            review_why = "asked_none"
        elif want["reviewer"] and want["reviewer"] != agent:
            reviewer, review_why = want["reviewer"], "asked"
        elif size == "big" and not reads and others:
            reviewer, review_why = others[0], "big"
        split = bool(want["split"])
        if split and (size == "small" or len(text) < SHORT) and not want.get("insist"):
            split, notes = False, [*notes, "not_worth_split"]
        cost = next(m for m in MODELS[agent] if m[0] == model)[1 if size == "small" else 2]
        usd = cost * (.4 if reads else 1) + (.3 * cost if reviewer else 0) + (.05 if split else 0)
        pieces = [] if not split else [
            {"title": _w("接口和数据", "API and data"), "by": agent, "not": _w("不碰页面", "leaves the page alone"), "done": _w("接口测试通过", "the API tests pass")},
            {"title": _w("页面", "The page"), "by": (others or [agent])[0], "not": _w("不改数据库", "leaves the database alone"), "done": _w("点一遍能用", "works when clicked through")}]
        return {"kind": "plan", "said": text, "task": want["task"] or text, "project": project, "reads": reads, "to": agent, "model": model,
                "why": "named" if want["to"] else "read" if reads else size, "reviewer": reviewer, "review_why": review_why,
                "split": split, "pieces": pieces, "pace": want["pace"], "tell_first": want["tell_first"], "notes": notes,
                "usd": round(usd, 2), "usd_strongest": round(STRONGEST[size] * (.4 if reads else 1), 2),
                "undo": not reads and known[project]["git"], "copy_first": not reads and not known[project]["git"]}

    def start(self, plan: dict, tell_first: bool) -> dict:
        with self.lock:
            self.n += 1
            now = self.now()
            j = {"id": f"n{self.n}", "project": plan["project"], "title": plan["task"][:80], "task": plan["task"], "said": plan["said"], "state": "running",
                 "phase": "doing", "by": [plan["to"], plan["model"]], "reviewer": plan["reviewer"], "started": now, "at": now,
                 "usd": None, "heard": None, "step": None, "result": None, "needs": None, "closed": None, "live": now, "plan": plan}
            if tell_first or plan["tell_first"]:
                j.update(state="needs the person", live=None, needs=self._tells())
            self.jobs.append(j)
            return {"id": j["id"]}

    @staticmethod
    def _tells() -> dict:
        return {"question": _w("它打算：先看现在的写法，只改用得到的两个文件，补一个测试。这样做行吗？",
                               "Its plan: read the code there is, change only the two files that need it, add a test. Go ahead?"),
                "options": [_w("行，开工", "Yes, go")], "recommended": 0,
                "meanwhile": _w("你回之前它不动文件。", "It touches no file until you answer.")}

    # -- what the person does to a job

    def act(self, what: str, job_id: str | None, value) -> dict:
        with self.lock:
            if what in ("stop_all", "stop_project"):
                hit = [j for j in self.jobs if j["state"] == "running" and (what == "stop_all" or j["project"] == value)]
                for j in hit:
                    self._stop(j)
                return {"ok": True, "stopped": len(hit)}
            j = self._tick(self._find(job_id))
            now = self.now()
            if what == "stop" and j["state"] in ("running", "needs the person"):
                self._stop(j)
            elif what == "go_on" and j["state"] == "stopped":
                self._run(j)
            elif what == "accept" and j["state"] == "done" and not j["closed"]:
                j["closed"] = "accepted"
            elif what == "undo" and j["state"] == "done" and j["result"]["undo"] and j["closed"] != "undone":
                j["closed"], j["was"] = "undone", j["closed"]
            elif what == "undo_back" and j["closed"] == "undone":
                j["closed"] = j.pop("was", None)
            elif what == "more" and j["state"] == "done" and not j["closed"]:
                j["said"] = value
                self._run(j)
            elif what == "answer" and j["needs"]:
                if type(value) is int and not 0 <= value < len(j["needs"]["options"]):
                    raise LookupError("no such answer")
                self._run(j)
            else:
                return {"ok": False, "why": "changed"}
            j["at"] = now
            return {"ok": True}

    def _stop(self, j: dict) -> None:
        j.update(state="stopped", live=None, step=None, needs=None, at=self.now())

    def _run(self, j: dict) -> None:
        j.update(state="running", phase="doing", live=self.now(), needs=None, result=None, closed=None)
        j["task"] = j["said"] = j["said"] or j["title"]["zh"]
        j.setdefault("plan", None)
        j["plan"] = j["plan"] or {"reads": False, "usd": j["usd"] or .1, "undo": True, "review_why": "small"}
