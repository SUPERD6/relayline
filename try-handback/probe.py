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
        self.plan, self.asked, self.lock, self.cwd = [], [], threading.Lock(), ""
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
                    return name, {p: given[p.lower()] for p in tools[name] if p.lower() in given}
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


def talk(who, at, say, *opts, plan):
    model.load(*plan)
    model.cwd = at
    code, out = start(at, "问", who, "--型号", "sonnet" if who == "claude" else "gemini-4-neon-high", *opts, "--", say)
    return code, out, (re.findall(r"对话号： *([\w-]+)", out) or [""])[-1]


def saw(words):
    """送给模型看的话里有没有 `words`。"""
    return any(words in json.dumps(b.get("messages") or b.get("contents") or "", ensure_ascii=False)
               or words in json.dumps(b.get("system") or b.get("systemInstruction") or "", ensure_ascii=False) for b in model.asked)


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
look = "dir" if WINDOWS else "ls"


at = new("probe")
(at / "test_z.py").write_text("def test():\n    pass\n"); (at / "z.py").write_text("print(1)\n")
env = {**ENV, **FAKE}
W = r"(?:[^cgp]\S*|c[^cd]\S*|g[^i]\S*|p[^y]\S*|c|g|p|ccx\S+|cd\S+|git\S+|python\S+)"
def go(cmd, deny=(), allow=("python -m py_compile", "python -m pytest", "ccx handoff", "git status", "git diff", "cd")):
    f = exam / "s.json"
    f.write_text(json.dumps({"permissions": {"allow": [f"command({x})" for x in allow], "deny": [f"command({x})" for x in deny]}}))
    model.load(("shell", cmd)); model.cwd = at
    r = subprocess.run([str(AGY), "-p", "go", "--mode", "accept-edits", "--settings", str(f), "--output-format", "json"], cwd=at, env=env,
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    last = json.dumps(model.asked[-1].get("contents"), ensure_ascii=False) if model.asked else ""
    got = "整段退出" if len(model.asked) == 1 else "拒并继续" if "deny rule" in last else "做了"
    out = re.findall(r'"(?:output|error)": "(.*?)"\}', last)
    print(got, "|", cmd, "| deny", list(deny), "|", (out or [""])[-1][-150:], flush=True)
print("== 只有 allow")
for c in ("python -m pytest -q test_z.py", "git status", "ccx handoff --unfinished --to claude", "python -c \"print(1)\"", "python z.py", "ls", "git status; python z.py",
          "git status && python z.py", "cd . ; git status", "python -m pytest -q test_z.py | Select-Object -Last 3", "python -m pytest -q test_z.py 2>&1"): go(c)
print("== deny")
for d in ("ls", "regex:^ls", "regex:^[^cgp].*", r"regex:^[^cgp]\S*", "regex:" + W, "regex:python z.*", "python z.py", "python -c", r"regex:python (?:[^\-]\S*|\-[^m]\S*|\-|\-m\S+)", r"regex:python \-c.*"):
    for c in ("ls", "ls -la", "python z.py", "python -c \"print(1)\"", "git status", "python -m pytest -q test_z.py", "git status; ls"): go(c, [d])
