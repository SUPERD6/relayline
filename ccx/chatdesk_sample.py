"""Made-up projects, AIs and jobs for `ccx ui --chat --demo`: the page's whole life without an AI, a login or a cost. It lives
in memory and ends with the page. It answers the calls of the shared interface that the page uses, in the interface's fields and
words. The rules that pick who does what here are for the show only; a text with two languages is {"zh": ..., "en": ...}."""
from __future__ import annotations

import secrets
import threading
import time

from . import apispec, chatdesk_hear as hear, modes, transcript


def _w(zh: str, en: str) -> dict:
    return {"zh": zh, "en": en}


# agent, model, what one job of size small / big costs, made up
MODELS = {"claude": [("sonnet", .12, .62), ("opus", .28, 1.4), ("haiku", .04, .2)],
          "codex": [("gpt-6.3-astra", .1, .55)],
          "antigravity": [("gemini-pro", .09, .5)]}
STEPS = (("does", 0), ("check", 9), ("reviews", 13), ("done", 21))       # seconds after the start
PLAN_TTL_S, KEEP = 900, 200
PROJECTS = [{"id": "p-shop", "name": "shop-api", "git": True, "here": True}, {"id": "p-docs", "name": "docs-site", "git": True},
            {"id": "p-photos", "name": "photos", "git": False}]
TESTED = {"p-shop": "pytest -q"}         # the command that tests it, clicked before the page was opened
FOUND = {"p-shop": ("pytest -q", None, "README.md"), "p-docs": ("npm test", "test: vitest run", "AGENTS.md")}          # what ccx finds: command, what that runs, where
BIG = ("重构", "支付", "付款", "迁移", "数据库", "登录", "结算", "整个", "refactor", "payment", "migrat", "database", "login", "checkout", "whole")


def _files(*rows: str) -> list[dict]:
    return [{"path": p} for p in rows]


def _by(agent: str, model: str) -> dict:
    return {"agent": agent, "model": model}


def _question() -> dict:
    return {"id": "n-41", "kind": "question", "ask": _w("折扣码过期按哪个时区算？", "Which time zone decides when a code expires?"),
            "options": [], "in_words": True, "yourself": "Type `ccx resume s1` and your answer after it, in quotes."}


def _seed(now: float) -> list[dict]:
    m = 60
    base = {"project": "p-shop", "mode": "write", "state": "done", "phase": None, "reviewer": None, "asked": None, "step": None, "need": None, "usd": None,
            "live": None, "taken": None, "undone": False, "undoable": True, "proof": "not_yet", "check": "missing", "ended": None}
    codex, sonnet = _by("codex", "gpt-6.3-astra"), _by("claude", "sonnet")
    return [{**base, **j} for j in (
        {"id": "s1", "title": _w("加折扣码功能", "Add discount codes"), "state": "blocked", "proof": "unfinished", "by": codex, "reviewer": sonnet,
         "started": now - 14 * m, "at": now - 3 * m, "ended": now - 3 * m, "usd": .31, "need": {**_question(), "since": now - 3 * m}},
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
                    "check_ran": "pytest tests/test_checkout.py", "files": _files("checkout.py", "tests/test_checkout.py")}},
        {"id": "s5", "project": "p-docs", "title": _w("重写安装说明第一页", "Rewrite the first install page"), "state": "said_done",
         "by": sonnet, "started": now - 160 * m, "at": now - 140 * m, "ended": now - 140 * m, "usd": .22, "proof": "not_reviewed",
         "proof_why": _w("能审它的两家现在都没空，没有人审过。", "Neither AI that could review it was free, so nobody did."),
         "check": "passed", "moved": {"from": _by("antigravity", "gemini-pro"), "to": sonnet, "why": _w("额度用完了", "its quota ran out")},
         "result": {"said": _w("第一页改成三步，补上了 Windows 的做法。", "The first page is now three steps and covers Windows."), "why_review": "none_free",
                    "files": _files("install.md")}},
        {"id": "s6", "title": _w("没有地址的订单不收", "Refuse orders without an address"), "by": codex, "reviewer": sonnet,
         "started": now - 300 * m, "at": now - 270 * m, "ended": now - 280 * m, "usd": .58, "taken": "yes", "proof": "reviewed", "check": "passed",
         "proof_why": _w("另一家审过，通过了。", "Another company reviewed it and passed it."),
         "result": {"said": _w("没有地址的订单会被拒绝，并说明缺了哪一项。", "Orders without an address are refused, and the message names what is missing."), "why_review": "big",
                    "check_ran": "pytest tests/test_orders.py", "reached": "yes", "files": _files("orders.py", "tests/test_orders.py"),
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
        self.now, self.n, self.spec = now, 0, apispec.load()
        self.jobs = _seed(now())
        self.plans: dict[str, dict] = {}
        self.confirms: dict[str, dict] = {}
        self.answered: dict[str, tuple] = {}         # request_id -> what was asked and answered: the same wish is not done twice
        self.seen: dict[str, tuple] = {}
        self.news = 0
        self.tested = dict(TESTED)
        self.lock = threading.RLock()

    def kind(self, name: str) -> None:
        """No call here needs the person's yes: nothing real happens."""

    def not_you(self, name: str, asked: dict) -> dict:
        raise NotImplementedError("asked only where a call needs a yes")

    def call(self, name: str, asked: dict) -> dict:
        lang = "zh" if asked.get("lang") == "zh" else "en"
        head = {"version": self.spec["version"], "at": round(self.now()), "stage": "trial", "made_up": True}
        try:
            if faults := apispec.asked_faults(self.spec, name, asked):
                raise Problem("bad_request", _w("; ".join(faults), "; ".join(faults)))
            words = [asked.get("say"), asked.get("wish", {}).get("task")]
            if not asked.get("not_secret") and any(transcript.redact(w, *transcript.COMMAND_SECRETS) != w for w in words if w):
                raise Problem("secret", _w("里面像是有密码或密钥。", "This looks like it holds a password or a key."))
            if name == "changes":
                out = self._changes(asked)
            else:
                with self.lock:
                    out = self._once(name, asked)
        except Problem as e:
            return {**head, "ok": False, "error": {"code": e.code, "say": e.say[lang]}}
        return {**head, "ok": True, "data": _said(out, lang)}

    def _once(self, name: str, asked: dict) -> dict:
        rid = asked.get("request_id") if name != "job" else None
        sign = repr((name, sorted((k, v) for k, v in asked.items() if k != "lang")))
        if rid not in self.answered:
            out = getattr(self, "_" + name)(asked)
            if rid:
                self.answered[rid] = sign, out
                while len(self.answered) > KEEP:
                    del self.answered[next(iter(self.answered))]
            return out
        if self.answered[rid][0] != sign:                        # one id, two different wishes
            raise BAD
        return self.answered[rid][1]

    # -- reading

    def _look(self, asked: dict) -> dict:
        self._tell()
        only, limit = asked.get("only"), asked.get("limit", 30)
        if not 0 < limit <= 200:
            raise BAD
        order = ["needs_you", "doing", "reviewing", "ended"]
        rows = sorted(map(self._row, self.jobs), key=lambda r: (order.index(r["lane"]), "taken" in r or "undone" in r, -r["changed_at"]))
        last = {p["id"]: max((j["at"] for j in self.jobs if j["project"] == p["id"]), default=0) for p in PROJECTS}
        total = round(sum(j["usd"] or 0 for j in self.jobs), 2)
        out = {"projects": [{**p, "last_at": last[p["id"]]} if last[p["id"]] else p for p in sorted(PROJECTS, key=lambda p: -last[p["id"]])],
               "agents": self._agents(rows), "jobs": rows[:limit], "needs": [self._need(j) for j in self.jobs if j["need"]],
               "spend": {"day": time.strftime("%Y-%m-%d", time.localtime(self.now())), "spent": {"usd": total}}}
        if only is not None:
            out = {k: v for k, v in out.items() if k in only}
        if "jobs" in out:
            out["counts"] = {k: sum(r["lane"] == k for r in rows) for k in order}
            if len(rows) > limit:
                out["more"] = str(limit)
        return {**out, "upto": str(self.news)}

    def _job(self, asked: dict) -> dict:
        j = self._tick(self._find(asked["id"]))
        r = j.get("result") or {}
        return {"job": self._row(j), "asked": j["asked"] or j["title"], "files": r.get("files", []), "files_from": "record", "steps": self._steps(j, r),
                "why_review": r.get("why_review") or j.get("why_review") or ("big" if j["reviewer"] else "small"),
                "sessions": [{"agent": j["by"]["agent"], "id": f"3f2a-{j['id']}"}], **{k: r[k] for k in ("said", "check_ran", "reached", "reviewer_said", "findings") if r.get(k) is not None}}

    @staticmethod
    def _steps(j: dict, r: dict) -> list[dict]:
        over = j["state"] in ("done", "said_done")
        return [{"what": "wrote", "who": "ai", "by": j["by"], "at": j["started"], "say": r.get("said") or _w("开始做。", "It began.")},
                *([{"what": "handed_over", "who": "ccx", "by": j["moved"]["to"], "say": j["moved"]["why"]}] if j.get("moved") else []),
                *([{"what": "checked", "who": "ccx", "say": r["check_ran"], "ok": True}] if over and r.get("check_ran") else []),
                *([{"what": "reviewed", "who": "ai", "by": j["reviewer"], "say": r["reviewer_said"], "ok": True}] if over and r.get("reviewer_said") else []),
                *([{"what": "taken", "who": "page", "at": j["at"], "say": _w("你收下了。", "You took it.")}] if j["taken"] in ("yes", "unreviewed") else []),
                *([{"what": "undone", "who": "page", "at": j["at"], "say": _w("你撤回了。", "You undid it."), "ok": True}] if j["undone"] else [])]

    def _text(self, asked: dict) -> dict:
        r = self._find(asked["id"]).get("result") or {}
        what = {"answer": r.get("said"), "check": r.get("check_ran"), "review": r.get("reviewer_said"),
                "diff": "\n".join(f"diff --git a/{f['path']} b/{f['path']}\n@@ -1 +1 @@\n-(sample) before\n+(sample) after" for f in r.get("files", []))}
        return {"text": what[asked["what"]] or ""}

    def _changes(self, asked: dict) -> dict:
        since, wait = asked.get("since"), asked.get("wait", 0)
        if not since.isdigit():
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
        return "needs_you" if j["need"] else "reviewing" if j["state"] == "running" and j["phase"] == "reviews" \
            else "doing" if j["state"] == "running" else "ended"

    def _row(self, j: dict) -> dict:
        can = ["stop"] if j["state"] == "running" else ["go_on"] if j["state"] == "stopped" else \
            ["go_on", "bring_back"] if j["undone"] else [*([] if j["taken"] else ["accept"]), "go_on", *(["undo"] if j["undoable"] else [])]
        row = {"id": j["id"], "rev": self._rev(j), "project": j["project"], "title": j["title"], "state": j["state"], "lane": self._lane(j), "proof": j["proof"],
               "by": j["by"], "asked_by": "user", "mode": j["mode"], "check": j["check"], "review": self._review(j), "spent": {} if j["usd"] is None else {"usd": j["usd"]},
               "changed_at": j["at"], "started_at": j["started"], "can": ["answer", *can] if j["need"] else can}
        if j["ended"]:
            row["ended_at"] = j["ended"]
        for k in ("reviewer", "step", "proof_why", "taken", "undone", "moved"):
            if j.get(k):
                row[k] = j[k]
        if j["undone"]:
            row["as_before"] = True
        if j["need"]:
            row["need"] = j["need"]["id"]
        return row

    @staticmethod
    def _review(j: dict) -> str:
        if j["proof"] == "not_reviewed":
            return "not_run"
        return "skipped" if not j["reviewer"] else "passed" if j["state"] == "done" else "not_yet"

    @staticmethod
    def _need(j: dict) -> dict:
        return {**j["need"], "project": j["project"], "job": j["id"]}

    def _agents(self, rows: list[dict]) -> list[dict]:
        now, hour, out = self.now(), 3600, []
        for agent, left, week, resets in (("claude", 64, 71, 2.2), ("codex", 31, 55, 1.4), ("antigravity", 0, 20, 3.6)):
            doing = [{"job": r["id"], "title": r["title"], "part": "reviews" if r["lane"] == "reviewing" else "does"} for r in rows if r["state"] == "running" and
                     (r["by"]["agent"] == agent if r["lane"] == "doing" else r.get("reviewer", {}).get("agent") == agent)]
            a = {"agent": agent, "installed": True, "signed_in": "yes", "usable": "yes" if left else "no", "last": False, "why": "", "left_pct": min(left, week),
                 "models": [m[0] for m in MODELS[agent]], "doing": doing,
                 "quota": [{"minutes": 300, "left_pct": left, "resets_at": now + resets * hour, "old": False},
                           {"minutes": 10080, "left_pct": week, "resets_at": now + 74 * hour, "old": False}]}
            out.append(a if left else {**a, "back_at": now + resets * hour, "handed_to": {"job": "s5", "from": {"agent": agent}, "to": {"agent": "claude"}}})
        return out

    def _tick(self, j: dict) -> dict:
        """A job started here goes on by the clock: work, checks, a review when there is one, done."""
        if j["state"] != "running" or not j["live"]:
            return j
        t, now = self.now() - j["live"], self.now()
        phase = [k for k, at in STEPS if t >= at][-1]
        tests = j["mode"] == "write" and j.get("test")
        if phase == "check" and not tests:
            phase = "reviews"
        if phase == "reviews" and not j["reviewer"]:
            phase = "done"
        if phase != j["phase"]:
            j["phase"], j["at"], j["check"] = phase, now, "missing" if not tests else "not_yet" if phase == "does" else "passed" if phase != "check" else j["check"]
        j["step"] = {"does": _w("在看相关的文件，准备动手。", "Reading the files it needs.") if t < 5 else _w("改到一半，在补测试。", "Half way, adding a test."),
                     "check": _w("ccx 在跑测试，不听 AI 自己说。", "ccx runs the tests itself."), "reviews": _w("只看改动的那部分。", "Reads only what changed.")}.get(phase)
        if phase == "done":
            state, proof, why = ("said_done", "own_word", _w("只看不改的活，没有另一家核对过它说的。", "It only looked: nobody else went over what it says.")) if j["mode"] == "read" else \
                ("done", "reviewed", _w("另一家审过，通过了。", "Another company reviewed it and passed it.")) if j["reviewer"] else \
                ("said_done", "own_word", _w("测试跑过了，但看不出有没有测到改的那几行。", "The tests passed; whether they touch the changed lines is not known.") if tests else
                 _w("没跑检查，也没有别人审，只有它自己说做完了。", "No check ran and nobody else reviewed it: only its own word."))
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
        return {"said": _w("（示例）按你说的改好了，补了 1 个测试。", "(Sample) Done as you asked, with one new test."), **found, **({"check_ran": j["test"]} if j.get("test") else {}),
                "files": _files("app/main.py", "tests/test_main.py")}

    # -- a plan and its start

    def _plan(self, asked: dict) -> dict:
        """From a wish that says what is to be done. What a sentence means was settled before (chatdesk.py)."""
        wish, key, now = asked["wish"], asked.get("picked"), self.now()
        if not wish["task"].strip():
            raise BAD
        self._known(wish)
        if key in [p["id"] for p in PROJECTS]:
            asked = {**asked, "project": key}
        elif key:
            try:
                wish = hear.pick(wish, key.removeprefix("same/"))
            except ValueError:
                raise BAD from None
        wish = dict(wish)
        got = self._same(wish) or self._no_such_model(wish) or self._nobody_left(wish)
        wish, project = got["wish"], self._which(wish["task"], asked)
        out = {"wish": wish, **({"project": project["id"]} if project else {})}
        ask = hear.question(wish, got["ask"], list(MODELS)) if got["ask"] else None if project else self._ask_project()
        if ask:
            return {**out, "ask": {"id": "ask-" + secrets.token_hex(3), "kind": "unclear", **ask}}
        plan = {"id": "plan-" + secrets.token_urlsafe(9), "project": project, "title": wish["task"][:80], "until": now + PLAN_TTL_S}
        who, reviewer, why_review = self._who(wish, project)
        plan |= who
        if plan["mode"] == "write" or "says_first" in plan["notes"]:
            plan["tests"] = self._tests(project["id"])
        if same := next((j for j in reversed(self.jobs) if (j["asked"], j["project"], j["mode"]) == (wish["task"], project["id"], plan["mode"])
                         and j["state"] not in ("failed", "stopped", "interrupted") and j["taken"] != "no" and not j["undone"]), None):
            plan |= {"same_as": same["id"], "notes": ["same_running" if same["state"] == "running" else "same_done", *plan["notes"]]}
        self.plans = {k: p for k, p in self.plans.items() if p["plan"]["until"] > now}
        while len(self.plans) >= 20:
            del self.plans[next(iter(self.plans))]
        self.plans[plan["id"]] = {"plan": plan, "wish": wish, "asked": wish["task"], "reviewer": reviewer, "why_review": why_review}
        return {**out, "plan": plan}

    @staticmethod
    def _same(wish: dict) -> dict | None:
        """The same one to do it and to review it."""
        reviewer = (wish.get("reviewer") or {}).get("agent")
        if not reviewer or reviewer != (wish.get("to") or {}).get("agent"):
            return None
        return {"wish": {k: v for k, v in wish.items() if k != "reviewer"}, "ask": {"about": "same", "agents": [reviewer], "n": "same"}}

    @staticmethod
    def _no_such_model(wish: dict) -> dict | None:
        """A model that was named is used or asked about, never quietly swapped for another. "pro" is short for "gemini-pro"."""
        for part, k in (("do", "to"), ("review", "reviewer")):
            who = wish.get(k) or {}
            if model := who.get("model"):
                full = next((m[0] for m in MODELS[who["agent"]] if m[0] == model or m[0].endswith("-" + model)), None)
                if not full:
                    return {"wish": {n: v for n, v in wish.items() if n != k}, "ask": {"about": "unknown", "agents": [f"{who['agent'].capitalize()} {model}"], "part": part, "n": "same"}}
                wish[k] = {**who, "model": full}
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
            if k in wish and wish[k]["agent"] not in MODELS:
                raise BAD

    @staticmethod
    def _which(text: str, asked: dict) -> dict | None:
        """Picked by hand, else named in the text, else the one the page has open."""
        known = {p["id"]: p for p in PROJECTS}
        for k in ("project", "open"):
            if k in asked and asked[k] not in known:
                raise GONE
        named = [p for p in PROJECTS if p["name"].lower() in text.lower()]
        return known[asked["project"]] if asked.get("project") else named[0] if len(named) == 1 else None if named else known.get(asked.get("open"))

    @staticmethod
    def _ask_project() -> dict:
        return {"ask": _w("这是哪个项目的活？", "Which project is this for?"), "options": [{"key": p["id"], "say": p["name"]} for p in PROJECTS]}

    def _who(self, wish: dict, project: dict) -> tuple[dict, dict | None, str]:
        """What the plan says, and who reviews what is written in the end, and why."""
        task = wish["task"]
        reads = (wish.get("mode") or modes.infer_mode(task)[0]) == "read"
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
            (None, "small") if size == "small" and project["id"] in self.tested else (others[0], "big" if size == "big" else "no_check") if others else (None, "none_free")
        reviewer = reviewer and _by(reviewer, (chosen and wish["reviewer"].get("model")) or MODELS[reviewer][0][0])
        first = bool(wish.get("tell_first")) and not reads                # its plan first, as a job that only reads
        cost = next(m for m in MODELS[agent] if m[0] == model)[1 if size == "small" else 2]
        usd = cost * (.4 if reads or first else 1) + (.3 * cost if reviewer and not first else 0)
        notes = [*(["quota_out"] if agent == "antigravity" else []), *(["not_split"] if wish.get("split") else []), *(["says_first"] if first else []),
                 *([] if reads or first or project["git"] else ["no_undo"])]
        return {"mode": "read" if reads or first else "write", "by": _by(agent, model), "why": "named" if wish.get("to") else "read" if reads else size,
                "why_review": "read" if first else why_review, **({"check": "project-tests"} if project["id"] in self.tested and not reads and not first else {}), **({"reviewer": reviewer} if reviewer and not first else {}), "cost": {"usd": round(usd, 2)}, "why_cost": "expected",
                "can_undo": "yes" if reads or first or project["git"] else "no", "notes": notes}, reviewer, why_review

    def _start(self, asked: dict) -> dict:
        kept = self.plans.pop(asked["plan"], None)
        if kept is None or kept["plan"]["until"] <= self.now():
            raise Problem("changed", _w("刚才那份打算放太久了。", "That plan is too old."))
        self.n += 1
        plan, wish, now = kept["plan"], kept["wish"], self.now()
        j = {"id": f"n{self.n}", "project": plan["project"]["id"], "title": plan["title"], "asked": kept["asked"], "state": "running", "phase": "does", "mode": plan["mode"],
             "by": plan["by"], "reviewer": plan.get("reviewer"), "why_review": plan["why_review"], "started": now, "at": now, "ended": None, "usd": None, "expected": plan["cost"]["usd"],
             "step": None, "result": None, "need": None, "taken": None, "live": now, "proof": "not_yet", "check": "not_yet" if plan.get("check") else "missing", "undone": False, "undoable": plan["mode"] == "write" and plan["can_undo"] == "yes",
             "test": self.tested.get(plan["project"]["id"]), "first": "says_first" in plan["notes"], "then": (kept["reviewer"], kept["why_review"])}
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
            self._touch(j, state="stopped", ended=self.now(), proof="unfinished", proof_why=None, live=None, step=None, held=j["need"], need=None)
        over = [] if hit or given != ["job"] else [{"job": asked["job"], "why": _w("它已经结束了。", "It had ended already.")}]
        return {"stopped": [j["id"] for j in hit], "stopping": [], "failed": over}

    def _accept(self, asked: dict) -> dict:
        j = self._allowed(asked, "accept")
        self._touch(j, need=None, taken="no" if not asked["ok"] else "unreviewed" if j["proof"] == "not_reviewed" or j["proof"] == "unfinished" and self._review(j) != "skipped" else "yes")
        return self._did(_w("收下了。", "Accepted.") if j["taken"] != "no" else _w("记下了：这个不要。", "Noted: not taken."), j)

    def _go_on(self, asked: dict) -> dict:
        self._known(asked)
        j = self._allowed(asked, "go_on")
        if j.get("held") and not asked.get("say"):                    # it was waiting for an answer when it was stopped: it waits again
            return self._did(_w("还是要你先回答。", "It still needs your answer first."), self._touch(j, state="blocked", need=j.pop("held")))
        if asked.get("mode") == "write" and j["mode"] == "read":
            reviewer, why = j.get("then") or (None, "small")
            j.update(mode="write", first=False, reviewer=reviewer, why_review=why, undoable=self._git(j), test=self.tested.get(j["project"]), check="not_yet" if j["project"] in self.tested else "missing")
        if (to := asked.get("to")) and to["agent"] != j["by"]["agent"]:
            new = _by(to["agent"], to.get("model") or MODELS[to["agent"]][0][0])
            if (j.get("reviewer") or {}).get("agent") == new["agent"]:
                j["reviewer"] = j["by"]
            j.update(by=new, moved={"from": j["by"], "to": new, "named": True, "why": _w("你换的", "you gave it over")})
        return self._did(_w("接着做了。", "It goes on."), self._run(j, asked.get("say")))

    @staticmethod
    def _git(j: dict) -> bool:
        return next(p["git"] for p in PROJECTS if p["id"] == j["project"])

    def _undo(self, asked: dict) -> dict:
        if asked.get("back") is True:
            return self._did(_w("找回来了。", "It is back."), self._touch(self._allowed(asked, "bring_back"), undone=False))
        j = self._allowed(asked, "undo")
        n, token = len((j.get("result") or {}).get("files", [])), "c-" + secrets.token_urlsafe(9)
        self.confirms[token] = {"job": j["id"], "asked": None, "until": self.now() + 120, "seen": self._rev(j),
                                "say": _w(f"撤回这件活：{n} 个文件回到开工前的样子。会先存一份，能找回来。", f"Undo this job: {n} file(s) go back to how they were. A copy is kept, so it can be brought back.")}
        return self._did(_w("要先确认是你本人。", "It has to be you."), j, did=False, confirm=self._confirming(token, "yours"))

    def _confirming(self, token: str, state: str) -> dict:
        c = self.confirms[token]
        return {"token": token, "kind": "person", "state": state, "say": c["say"], "until": c["until"]}

    def _confirm(self, asked: dict) -> dict:
        """Made up: two seconds after it was asked for, the check on the person has passed."""
        token = asked["token"]
        c = self.confirms.get(token)
        if not c:
            raise GONE
        j, now = self._find(c["job"]), self.now()
        if now > c["until"] or c["seen"] != self._rev(j):
            raise LATE
        c["asked"] = c["asked"] or now
        if now - c["asked"] < 2:
            return self._did(_w("（示例）假装电脑正在核对是不是你。", "(Sample) Pretending that the computer checks that it is you."), j, did=False, confirm=self._confirming(token, "asked"))
        del self.confirms[token]
        return self._did(_w("撤回了。", "Undone."), self._touch(j, undone=True))

    def _tests(self, project: str) -> dict:
        cmd, (found, means, where) = self.tested.get(project), FOUND.get(project, (None, None, None))
        state = "agreed" if cmd else "found" if found else "none"
        say = {"agreed": _w("以后都用这条测试命令。要换，就选一条或自己写一条。", "This command tests every job from here on. To change it, pick one or write your own."),
               "found": _w("找到了这个项目的测试命令。点一次，以后在这里派的活做完都会跑它；没点之前不跑。", "This looks like the command that tests the project. Click it once and every job from here is tested with it; until then it is not run."),
               "none": _w("没找到这个项目的测试命令（不等于没有）。知道的话，自己写一条。", "No command that tests this project was found, which does not mean there is none. If you know it, write it here.")}[state]
        options = [{"key": "found", "say": found + (f"  ({means})" if means else "")}] if found and found != cmd else []
        return {"state": state, "cmd": cmd or found, "means": means if (cmd or found) == found else None, "where": where if not cmd else None,
                "ask": {"id": "tests-" + project, "kind": "tests", "ask": say, "in_words": True, "options": [*options, *([{"key": "off", "say": _w("不再跑测试", "Run no tests any more")}] if cmd else [])]}}

    def _tests_answer(self, asked: dict) -> dict:
        project, option, own = asked["need"].removeprefix("tests-"), asked.get("option"), (asked.get("say") or "").strip()
        if project not in [p["id"] for p in PROJECTS] or bool(option) == bool(own) or option and option not in [o["key"] for o in self._tests(project)["ask"]["options"]]:
            raise BAD
        self.tested.pop(project, None)
        if option != "off":
            self.tested[project] = cmd = own or FOUND[project][0]
            return {"done": {"did": True, "say": _w(f"记下了：以后在这里派的活，做完都会跑 `{cmd}`。", f"Noted: every job from here is tested with `{cmd}` when it is done.")}}
        return {"done": {"did": True, "say": _w("好，以后新派的活做完不跑测试。", "Noted: new jobs from here are not tested any more.")}}

    def _answer(self, asked: dict) -> dict:
        if asked["need"].startswith("tests-"):
            return self._tests_answer(asked)
        j = next((j for j in self.jobs if j["need"] and j["need"]["id"] == asked.get("need")), None)
        if not j:
            raise LATE
        if asked.get("option") or not asked.get("say"):
            raise BAD
        return self._did(_w("它接着做了。", "It goes on."), self._run(j))

    def _run(self, j: dict, say: str | None = None) -> dict:
        j.setdefault("expected", .1)
        j.setdefault("first", False)
        if say:
            j["asked"] = say
        return self._touch(j, state="running", phase="does", live=self.now(), need=None, held=None, result=None, taken=None, undone=False, ended=None, proof="not_yet", proof_why=None)


def _said(value, lang: str):
    """The same, each text with two languages in the one asked for."""
    if isinstance(value, dict):
        return value[lang] if value.keys() == {"zh", "en"} else {k: _said(v, lang) for k, v in value.items() if v is not None}
    return [_said(v, lang) for v in value] if isinstance(value, list) else value
