"""「交回」先用假的走一遍：不启动任何 AI，不花额度，只在临时文件夹里写假的对话记录。

    python 假AI先走一遍.py <relayline 源码文件夹>

每一行是一种回来的走法，各用一个全新的临时文件夹：甲先停，乙接着做，再回到甲，看 ccx 对甲说了什么。
「必须说」的有一条没说，退出码 1，先别花额度真跑。「现在不说」是已知的缺口，只列出来，不算没过。
"""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

if len(sys.argv) != 2 or not (Path(sys.argv[1]) / "tests" / "test_takeover.py").is_file():
    sys.exit(__doc__)
SRC = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(SRC), str(SRC / "tests")]
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import test_takeover as T                     # noqa: E402  假的 Claude 记录
import test_takeover_antigravity as G         # noqa: E402  假的 Antigravity 记录

ASK = "Do TASK.md: write a.py, then b.py, then c.py, each with its test"
C_OLD, C_NEXT, C_NEW = T.CSID, "cccccccc-1111-4222-8333-444444444444", "dddddddd-0000-4000-8000-000000000001"
A_OLD, A_NEXT, A_NEW = G.CID, "bbbb2222-3333-4444-8555-666677778888", "eeeeeeee-0000-4000-8000-000000000001"
NOTE = "b.py and test_b.py are done and pass. Next: c.py. Do not redo a.py or b.py."
OWN = "earlier {} conversation in this folder"          # 甲被告知：你自己上一段停在半路
NEWER = "newer conversation here since"                 # 并且提醒：后来有别的对话动过，先查
TOLD = "Do not redo a.py or b.py"                         # 只有交接里才有这句；c.py 在原始要求里也有，不能拿来判
BUSY = "change no file for that work until they say so"   # 乙还在做：先问，别动文件


def stamp(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


class Back(T.Base):
    conversation = G.Base.conversation

    def setUp(self):
        super().setUp()
        self.agy = Path(self.tmp.name) / "agy"
        self.env["CCX_AGY_HOME"] = os.environ["CCX_AGY_HOME"] = str(self.agy)
        subprocess.run(["git", "init", "-q", str(self.work)], check=True)

    def runTest(self):
        pass

    def claude_at(self, *tail, ask, age, sid):
        self.claude([{**x, "timestamp": stamp(age)} for x in T.claude_lines(*T.tool("Edit"), *tail, ask=ask)], age=age, sid=sid)

    def agy_at(self, *tail, ask, age, cid):
        rows = [G.user(ask), G.step(G.EDIT), G.result(), *tail]
        self.conversation(*[{**r, "created_at": stamp(age)} for r in rows], cid=cid, age=age)

    def opened(self, who, sid, source="startup"):
        hook = {"conversationId": sid, "cwd": str(self.work), "hookEventName": "SessionStart"} if who == "antigravity" else \
            {"hook_event_name": "SessionStart", "source": source, "session_id": sid}
        return self.delta(who, hook=hook)

    def typed(self, who, sid):
        return self.ccx("turn", "--as", who, stdin=json.dumps({
            "hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": "接着做", "cwd": str(self.work)})).stdout

    def back(self, first, how, other_is, way, note):
        """甲 `first` 停下（quota 额度用完 / killed 被结束）→ 乙接 → 甲回来（new 新开 / resumed 重开旧对话 /
        typed 旧窗口没关，直接打字）。返回 ccx 对甲说的话。"""
        long_ago, now = 3 * 3600, 5 if other_is == "working" else 600
        if first == "claude":
            self.claude_at(*([T.QUOTA_CLAUDE] if how == "quota" else []), ask=ASK, age=long_ago, sid=C_OLD)
            self.opened("antigravity", A_NEXT)
            self.agy_at(*([] if other_is == "working" else [G.step(text="b.py is done.", i=9)]), ask="接着做", age=now, cid=A_NEXT)
        else:
            self.opened("antigravity", A_OLD)             # 真用时，旧对话第一次打开就被钩子记住了
            self.agy_at(*([G.result(3, error="quota exceeded, usage limit reached")] if how == "quota" else []),
                        ask=ASK, age=long_ago, cid=A_OLD)
            self.opened("claude", C_NEXT)
            self.claude_at(*([] if other_is == "working" else [T.DONE_CLAUDE]), ask="接着做", age=now, sid=C_NEXT)
        if note:
            other = "antigravity" if first == "claude" else "claude"
            r = self.ccx("handoff", "--by", other, "--to", first, NOTE)
            assert r.returncode == 0, r.stdout + r.stderr
        old, new = (C_OLD, C_NEW) if first == "claude" else (A_OLD, A_NEW)
        if way == "typed":
            return self.typed(first, old)
        return self.opened(first, new if way == "new" else old, "startup" if way == "new" else "resume")

    def how_to_return(self, first):
        """乙照提示读接手材料（--print），里面有没有教它怎么交回给甲。返回（有没有，要有的那句）。"""
        other = "antigravity" if first == "claude" else "claude"
        if first == "claude":
            self.claude_at(ask=ASK, age=3600, sid=C_OLD)
        else:
            self.agy_at(ask=ASK, age=3600, cid=A_OLD)
        r = self.ccx("handoff", "--from-transcript", first, "--session", C_OLD if first == "claude" else A_OLD, "--to", other, "--print")
        assert r.returncode == 0 and "TASK.md" in r.stdout, r.stdout + r.stderr
        want = f"ccx handoff --by {other} --to {first}"
        return want in r.stdout, want


MUST, KNOWN = [], []
for who in ("claude", "antigravity"):
    for stop in ("quota", "killed"):
        MUST += [(who, stop, "working", "new", False, [BUSY]),
                 (who, stop, "finished", "new", False, [OWN.format(who), NEWER]),
                 (who, stop, "finished", "new", True, [TOLD])]
        KNOWN += [(who, stop, "working", "resumed", False), (who, stop, "finished", "resumed", False)]
        if who == "claude":
            MUST += [(who, stop, "finished", "resumed", True, [TOLD]), (who, stop, "finished", "typed", True, [TOLD])]
            KNOWN += [(who, stop, "working", "typed", False), (who, stop, "finished", "typed", False)]
        else:
            KNOWN += [(who, stop, "finished", "resumed", True)]
WORDS = {"quota": "额度用完", "killed": "被结束", "working": "乙还在做", "finished": "乙做完了", "new": "新开对话",
         "resumed": "重开旧对话", "typed": "旧窗口直接打字", True: "写了交接", False: "没写交接"}


def one(row):
    t = Back()
    t.setUp()
    try:
        return t.back(*row[:5])
    finally:
        t.tearDown()


def name(row):
    return "，".join([row[0], *(WORDS[x] for x in row[1:5])])


bad = 0
for row in MUST:
    said = one(row)
    ok = all(w in said for w in row[5])
    bad += not ok
    print("过  " if ok else "没过", name(row), "" if ok else "｜ccx 说的是：" + (said.strip()[:200] or "（一个字没说）"))
for who in ("claude", "antigravity"):
    t = Back()
    t.setUp()
    try:
        ok, want = t.how_to_return(who)
    finally:
        t.tearDown()
    bad += not ok
    print("过  " if ok else "没过", f"{who} 停了，接手的那家读接手材料，知道怎么交回", "" if ok else f"｜材料里没有「{want}」")
print("\n已知现在不说的（只列出来）：")
for row in KNOWN:
    print("不说" if not any(w in one(row) for w in ("handoff", "mid-task", TOLD)) else "会说", name(row))
print(f"\n必须说的 {len(MUST) + 2} 种，没过 {bad} 种")
sys.exit(1 if bad else 0)
