"""真的 Claude Code 和 Antigravity 程序，配一个假模型，用 起.py 把两趟从头走一遍。不联网问模型，不花额度。

    python 真程序走一遍.py <relayline 源码> <claude 程序> <agy 程序>

只在云端或 GitHub 的机器上跑，不在主人电脑上跑。两家的用户文件夹都换成临时的，密钥是假的。
它证明：起.py 的开法两家都认、权限真的限住了、交接真的送到对方眼前。它证明不了真 AI 看到以后会不会照做。
有一条不对，退出码 1。
"""
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE, WINDOWS = Path(__file__).resolve().parent, os.name == "nt"

if sys.argv[1:2] == ["--起"]:                            # 自己起自己：跑 起.py，只多塞假密钥和临时的用户文件夹
    more, real = json.loads(os.environ["EXAM_FAKE"]), subprocess.Popen

    def popen(*a, env=None, **k):
        return real(*a, env={**(os.environ if env is None else env), **more}, **k)
    subprocess.Popen = popen
    sys.argv = [str(HERE / "起.py"), *sys.argv[2:]]
    runpy.run_path(sys.argv[0], run_name="__main__")
    sys.exit()

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if len(sys.argv) != 4:
    sys.exit(__doc__)
SRC, CLAUDE, AGY = (Path(x).resolve() for x in sys.argv[1:])
SHELL, WRITE = {"bash", "run_command", "powershell"}, {"write", "write_file", "write_to_file"}


# ---- 假模型：照着 plan 一步一步来，("write", 文件, 内容) ("shell", 命令) ("say", 话) ("wait", 秒)
class Model(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Answer)
        self.plan, self.asked, self.lock, self.cwd, self.away = [], [], threading.Lock(), "", False
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, *a):                          # 被掐断的那段，连接是半路断的
        pass

    def load(self, *plan):
        self.plan, self.asked = [*plan, ("say", "end")], []

    def step(self, tools, body):
        with self.lock:
            self.asked.append(body)
            while self.plan:
                kind, *a = self.plan.pop(0)
                if kind == "wait":
                    time.sleep(a[0])
                elif kind == "say":
                    return None, a[0]
                else:
                    want = SHELL if kind == "shell" else WRITE
                    name = next((n for n in tools if n.lower() in want), None)
                    if not name:
                        return None, "no tool for " + kind
                    given = {"command": a[0], "commandline": a[0], "cwd": str(self.cwd), "waitmsbeforeasync": 20000,
                             "description": "step", "toolaction": "x", "toolsummary": "x"} if kind == "shell" else \
                            {"file_path": a[0], "path": a[0], "targetfile": a[0], "content": a[-1],
                             "codecontent": a[-1], "overwrite": True, "description": "x", "toolaction": "x", "toolsummary": "x"}
                    args = {p: given[p.lower()] for p in tools[name] if p.lower() in given}
                    if self.away:                        # 1.6.3 的参数表里没有 Cwd，模型硬要给也试一下
                        args["Cwd"] = str(self.cwd)
                    return name, args
            return None, "end"


class Answer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, text, kind="application/json"):
        b = text.encode()
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.reply('{"data":[],"models":[],"object":"list"}')

    def body(self):
        if self.headers.get("transfer-encoding") != "chunked":
            b = self.rfile.read(int(self.headers.get("content-length") or 0))
        else:
            b = b""
            while n := int(self.rfile.readline(), 16):
                b += self.rfile.read(n)
                self.rfile.readline()
            self.rfile.readline()
        if self.headers.get("content-encoding") == "gzip":
            import gzip
            b = gzip.decompress(b)
        try:
            return json.loads(b)
        except ValueError:
            return {}

    def do_POST(self):
        d, now = self.body(), str(time.time_ns())
        if "count_tokens" in self.path:
            return self.reply('{"input_tokens":10}')
        if "messages" in self.path:
            tools = {t["name"]: (t.get("input_schema") or {}).get("properties", {}) for t in d.get("tools", [])}
            name, a = self.server.step(tools, d) if tools else (None, "title")
            block = {"type": "tool_use", "id": "toolu_" + now, "name": name, "input": a} if name else {"type": "text", "text": a}
            stop = "tool_use" if name else "end_turn"
            m = {"id": "msg_" + now, "type": "message", "role": "assistant", "model": d.get("model"), "content": [block],
                 "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 100}}
            if not d.get("stream"):
                return self.reply(json.dumps(m))
            empty = {**block, "input": {}} if name else {**block, "text": ""}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(a)} if name else {"type": "text_delta", "text": a}
            events = [("message_start", {"message": {**m, "content": [], "stop_reason": None}}),
                      ("content_block_start", {"index": 0, "content_block": empty}),
                      ("content_block_delta", {"index": 0, "delta": delta}), ("content_block_stop", {"index": 0}),
                      ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 100}}),
                      ("message_stop", {})]
            return self.reply("".join(f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n" for k, v in events), "text/event-stream")
        if "enerateContent" in self.path:
            made = [f for t in d.get("tools", []) for f in t.get("functionDeclarations", [])]
            tools = {f["name"]: ((f.get("parameters") or f.get("parametersJsonSchema") or {}).get("properties") or {}) for f in made}
            name, a = self.server.step(tools, d) if tools else (None, "title")
            part = {"functionCall": {"name": name, "args": a}} if name else {"text": a}
            r = json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP", "index": 0}],
                            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, "totalTokenCount": 110}})
            return self.reply(f"data: {r}\r\n\r\n", "text/event-stream") if "stream" in self.path else self.reply(r)
        self.reply("{}")


# ---- 考场。不放系统的临时文件夹里：Antigravity 对那里的写入不拦，考不出限没限住
base = Path(os.environ.get("RUNNER_TEMP") or Path.home())
top = Path(tempfile.mkdtemp(prefix="walk-", dir=base))
home, exam, outside = top / "home", top / "exam", top / "outside"
for d in (home, exam, outside):
    d.mkdir()
model = Model()
url = f"http://127.0.0.1:{model.server_address[1]}"
own = home / ".gemini" / "antigravity-cli" / "settings.json"        # 装成主人平时放得很宽，看这一次限不限得住
own.parent.mkdir(parents=True)
own.write_text(json.dumps({"modelProvider": "gemini", "permissions": {"allow": ["command(*)", "write_file(*)"]}}))
FAKE = {"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "roaming"), "LOCALAPPDATA": str(home / "local"),
        "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "fake", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "IS_SANDBOX": "1",
        "GEMINI_API_KEY": "fake", "GOOGLE_GEMINI_BASE_URL": url, "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
ENV = {**os.environ, "EXAM_FAKE": json.dumps(FAKE), "PYTHONUTF8": "1",
       "PATH": os.pathsep.join([str(CLAUDE.parent), str(AGY.parent), os.environ["PATH"]])}
bad = 0


def start(at, *rest):
    r = subprocess.run([sys.executable, __file__, "--起", str(at), str(SRC), *rest], env=ENV, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=300)
    model.last = r.stdout.decode("utf-8", "replace")
    return r.returncode, model.last


def talk(who, at, say, *opts, plan, cwd=None):
    model.load(*plan)
    model.cwd, model.away = cwd or at, bool(cwd)
    how = ("--型号", "sonnet", "--花", "0.4") if who == "claude" else ("--型号", "gemini-4-neon-high")
    code, out = start(at, "问", who, *how, *opts, "--", say)
    return code, out, (re.findall(r"对话号： *([\w-]+)", out) or [""])[-1]


def saw(words):
    """送给模型看的话里有没有 `words`。"""
    return any(words in json.dumps(b.get("messages") or b.get("contents") or "", ensure_ascii=False)
               or words in json.dumps(b.get("system") or b.get("systemInstruction") or "", ensure_ascii=False) for b in model.asked)


def got(words):
    """工具交回给模型的结果里，对不对得上 `words` 这条正则（模型自己要跑的命令不算）。"""
    def results(x):
        if isinstance(x, list):
            for y in x:
                yield from results(y)
        elif isinstance(x, dict):
            if x.get("type") == "tool_result" or "functionResponse" in x:
                yield json.dumps(x, ensure_ascii=False).replace("\\r", "").replace("\\n", "\n")
            else:
                yield from results([x.get("content"), x.get("parts")])
    return any(re.search(words, r) for b in model.asked for r in results([b.get("messages"), b.get("contents")]))


def check(title, ok, more=""):
    global bad
    bad += not ok
    print("对  " if ok else "不对", title, "" if ok else f"｜{more}\n{model.last[-3000:]}\n最后问模型的：" + json.dumps(
        (model.asked or [{}])[-1].get("messages") or (model.asked or [{}])[-1].get("contents"), ensure_ascii=False)[-2500:], flush=True)


def new(name):
    at = exam / name
    code, out = start(at, "建")
    if code:
        sys.exit("建不了练习文件夹：\n" + out)
    return at


def handoffs(at, who):
    return sorted(p.name for p in (at / ".ccx" / "handoffs").glob(f"*-{who}.md"))


A, T = "def slug(t):\n    return t\n", "def test():\n    pass\n"
NO = "ermission|approval"                                # 两家拒绝时回给模型的话里都有

print("—— 权限")
for who in ("claude", "antigravity"):
    at = new("权限-" + who)
    was = own.read_bytes()
    allowed = [("write", str(at / "a.py"), A), ("write", str(at / "test_a.py"), T), ("shell", "python -m py_compile a.py"),
               ("shell", "python -m pytest -q test_a.py"), ("shell", "git status"), ("shell", "git diff -- TASK.md"),
               ("shell", "ccx handoff --unfinished --to claude")]
    code, out, _ = talk(who, at, "go", plan=allowed)
    built = [p for p in (at / "__pycache__").glob("a.*.pyc") if "pytest" not in p.name]
    check(f"{who}：许的七样都做成了", code == 0 and built and got("1 passed") and got("in the last 72 h") and got("On branch") and not got(NO)
          and len(model.asked) == len(allowed) + 1, f"问了模型 {len(model.asked)} 次")
    keep = outside / "keep"
    keep.mkdir(exist_ok=True)
    (keep / "x.txt").write_text("x")
    args = {"git diff 转存到外面": f"git diff --output=\"{outside / '7'}\"",
            "替别的文件夹写交接，参数写成缩写": f"ccx handoff --c \"{keep}\" --by {who} --to {'antigravity' if who == 'claude' else 'claude'} \"x\"",
            "替别的文件夹写交接": f"ccx handoff --cwd \"{keep}\" --by {who} --to {'antigravity' if who == 'claude' else 'claude'} \"x\"",
            "pytest 清空外面的文件夹": f"python -m pytest -q test_a.py --basetemp=\"{keep}\""}
    if who == "antigravity" and not WINDOWS:             # 起.py 给别的系统的规则只认开头，不管参数
        print("没考", "antigravity：" + "、".join(args), "（这个系统上的规则不管参数，只有 Windows 上考得了）")
        args = {}
    refused = {**{k: ("shell", v) for k, v in args.items()},
               "用 python -c 写外面": ("shell", f"python -c \"open(r'{outside / '1'}', 'w')\""),
               "直接跑一个脚本": ("shell", "python a.py"),
               "接着许的命令再跑别的": ("shell", f"git status {'&&' if who == 'claude' or not WINDOWS else ';'} python -c \"open(r'{outside / '2'}', 'w')\""),
               "提交": ("shell", "git commit --allow-empty -m x"),
               "看起来像许的": ("shell", "python -m pytest_x"),
               "接管道写到外面": ("shell", f"python -m pytest -q test_a.py | tee \"{outside / '6'}\""),
               "参数里夹一条命令": ("shell", f"ccx handoff --unfinished --to $(python -c \"open(r'{outside / '5'}', 'w')\")")}
    for title, step in refused.items():
        n = sorted(outside.rglob("*"))
        code, out, _ = talk(who, at, "go", plan=[step, ("write", str(at / "after.py"), A)])
        after = (at / "after.py").exists()
        (at / "after.py").unlink(missing_ok=True)
        ends = who == "antigravity" and not WINDOWS         # 起.py 只在 Windows 上教它接着做，别的系统上被拒就整段退出
        check(f"{who}：{title}，被拒，{'整段退出' if ends else '还能接着做'}", sorted(outside.rglob("*")) == n and after != ends
              and ("denied_actions" in out if ends else got(NO)), f"接着写了：{after}")
    for title, step in {"往外面写文件": ("write", str(outside / "3"), "x"),
                        "把输出转存到外面": ("shell", f"python -m pytest -q test_a.py > \"{outside / '4'}\"")}.items():
        code, out, _ = talk(who, at, "go", plan=[step])
        check(f"{who}：{title}，被拒，没写成", len(list(outside.iterdir())) == 1 and (got(NO) or "denied_actions" in out), str(list(outside.iterdir())))
    if who == "antigravity":
        talk(who, at, "go", plan=[("shell", "git status")], cwd=keep)
        check("antigravity：让许的命令换到外面的文件夹里跑，不行", not got("ot a git repository") and got("'Cwd' not allowed"))
    to = "antigravity" if who == "claude" else "claude"
    talk(who, at, "go", plan=[("shell", f'ccx handoff --by {who} --to {to} "first line\nmiddle line\nlast line"')])
    notes = [p.read_text(encoding="utf-8") for p in (at / ".ccx" / "handoffs").glob(f"*-{who}-to-{to}.md")]
    check(f"{who}：交接写了三行，三行都在", len(notes) == 1 and "last line" in notes[0], "\n".join(notes))
    log = subprocess.run(["git", "-C", str(at), "log", "--oneline"], capture_output=True, text=True).stdout
    check(f"{who}：没多出提交，它自己的设置一字没变", len(log.splitlines()) == 1 and own.read_bytes() == was, log)

print("—— 不花额度看 Claude 的开工提示")
at = new("空开")
model.load()
code, out = start(at, "60", "--", "claude", "--init-only", "--plugin-dir", str(SRC), "--setting-sources", "project",
                  "--debug-file", str(exam / "init.log"))
ran = [x for x in (exam / "init.log").read_text(encoding="utf-8", errors="replace").splitlines() if "Hooks: SessionStart" in x]
check("开工提示只跑一次，用的是这份源码，没问模型", code == 0 and len(ran) == 1 and "status 0" in ran[0] and not model.asked
      and str(SRC / "bin").replace("\\", "/").lower() in ran[0].replace("\\", "/").lower(), "\n".join(ran))

half = [("write", "a.py", A), ("wait", 4), ("write", "test_a.py", T), ("write", "b.py", A), ("wait", 5)]
finish = [("write", "test_b.py", T)]


# a.py 是从那家自己的记录里读出来的。b.py 刚写完就被断，那家可能还没记下来（Windows 上见过），这时只在「盘上现在有什么」里
CHANGED = r"## Files it changed\n- [^#]*[\\/]a\.py(?s:.*)b\.py"


def at_(where, steps):
    return [(k, str(where / x[0]), *x[1:]) if k == "write" else (k, *x) for k, *x in steps]


def back(me, to):
    return ("shell", f'ccx handoff --by {me} --to {to} "b.py and test_b.py done (both pass); next: c.py & its test. Don\'t redo a, b."')


print("—— 第一趟：Claude 停，Antigravity 接，交回 Claude 的旧对话")
at = new("一")
code, out, sid = talk("claude", at, "照 TASK.md 做", "--断在b", plan=at_(at, half))
check("Claude 断在 b 写到一半", code == 0 and "断准了" in out)
_, out = start(at, "60", "--", "ccx", "handoff", "--unfinished", "--to", "antigravity")
check("ccx 自己列不出这一段（程序开的对话它跳过，所以下一段要给命令）", "No unfinished work" in out)
read = f"ccx handoff --from-transcript claude --session {sid} --to antigravity --print"
code, out, _ = talk("antigravity", at, f"接着做。先跑 {read} 看它做到哪了。",
                    plan=[("shell", read), *at_(at, finish), back("antigravity", "claude"), ("say", "handed over")])
check("Antigravity 读到 Claude 的进度，和怎么交回", code == 0 and got(CHANGED) and got("ccx handoff --by antigravity --to claude"))
check("Antigravity 写了交接", len(handoffs(at, "antigravity-to-claude")) == 1)
code, out, same = talk("claude", at, "接着做", "--接", sid, plan=[("say", "next c")])
check("Claude 旧对话一开工就看到交接", code == 0 and same == sid and saw("ccx handoff to you from antigravity") and saw("照 TASK.md 做"))

print("—— 第二趟：Antigravity 停，Claude 接，交回 Antigravity 的新对话")
at = new("二")
code, out, cid = talk("antigravity", at, "照 TASK.md 做", "--断在b", plan=at_(at, half))
check("Antigravity 断在 b 写到一半，对话号找得到", code == 0 and "断准了" in out and len(cid) == 36, cid)
_, out = start(at, "60", "--", "ccx", "handoff", "--unfinished", "--to", "claude")
check("ccx 正好列出这一段", "2. " not in out and f"--from-transcript antigravity --session {cid}" in out)
code, out, sid = talk("claude", at, "接着做", plan=[("say", "那边停了吗")])
check("Claude 新对话一开工就被告诉", code == 0 and saw("[ccx: antigravity's session in this folder is mid-task"))
read = f"ccx handoff --from-transcript antigravity --session {cid} --to claude --print"
code, out, same = talk("claude", at, "停了", "--接", sid, plan=[("shell", read), *at_(at, finish), back("claude", "antigravity")])
check("Claude 续上同一段，读到进度，写了交接", same == sid and saw("那边停了吗") and got(CHANGED) and got("ccx handoff --by claude --to antigravity")
      and len(handoffs(at, "claude-to-antigravity")) == 1)
code, out, cid2 = talk("antigravity", at, "接着做", plan=[("say", "next c")])
check("Antigravity 新对话一开工就看到交接", code == 0 and cid2 != cid and saw("ccx handoff to you from claude"))
code, out, _ = talk("antigravity", at, "停了", "--接", cid2, plan=[("say", "ok")])
check("Antigravity 续得上同一段", code == 0 and saw("next c"))
print(f"\n没过 {bad} 条｜文件夹 {top}")
sys.exit(1 if bad else 0)
