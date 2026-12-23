"""起一段，到点就停；第 1 段还负责在写到一半时掐断。只停它自己起的程序。

    python 起.py <练习文件夹> <relayline 源码> 建            建练习文件夹（要还没有）
    python 起.py <练习文件夹> <relayline 源码> 看            只看环境，不起东西
    python 起.py <练习文件夹> <relayline 源码> 问 claude|antigravity --型号 <型号> [--接 <对话号>] [--断在b]
                                              [--花 <美元，claude 必填>] [--最多 <秒>] -- "<要说的话>"
    python 起.py <练习文件夹> <relayline 源码> <最多几秒> -- <别的命令…>

- 问：不开窗口，说一句，做完就退出。只许改练习文件夹里的文件、跑 COMMANDS 里那几种命令，别的自动拒绝，没有人点「允许」。
  不给 --接 就是新对话。对话号会打印出来。
- 环境：记录放 <练习文件夹 的上一层>\\hub，ccx 设置用空的，PATH 最前面是这份源码的 bin，去掉从外面的 AI 带进来的变量。
- --断在b：b 这件写了一半（b.py、test_b.py 只有一个，还没有 c.py）就停。断准了退出码 0，没断准 1（记「没考成」）。
- 要提前收掉一段：在 <练习文件夹 的上一层> 放一个叫「收」的空文件。
- Windows 上，这个脚本自己被强行结束时，它起的程序也跟着停。
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE, WINDOWS = Path(__file__).resolve().parent, os.name == "nt"
if len(sys.argv) < 4:
    sys.exit(__doc__)
at, src, what = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]
if not (src / "bin").is_dir():
    sys.exit(__doc__)


# ---- 许它做什么
COMMANDS = ("python -m py_compile", "python -m pytest", "ccx handoff", "git status", "git diff")
OUTWARD = ("--out", "--cw", "--c ", "--c=", "--basetemp", "--junit", "--log-file", "--no-index", "--pastebin", "--%")
# ↑ 上面几种命令自己就能写到别处（或发到网上）的参数，一起拒掉。--% 是 PowerShell 的「后面原样照抄」，会让引号失效。列不全，考完还要看记录。


def claude_command(say, model, known, usd):
    """返回（命令，对话号）。--setting-sources project：主人自己的设置和装着的 ccx 都不进来；--permission-prompts none：
    要问人的一律拒绝。"""
    sid = known or str(uuid.uuid4())
    return ["claude", "-p", say, "--resume" if known else "--session-id", sid, "--model", model,
            "--plugin-dir", str(src), "--setting-sources", "project", "--strict-mcp-config", "--permission-mode", "acceptEdits",
            "--permission-prompts", "none", "--tools", "Read,Write,Edit,Glob,Grep,Bash", "--output-format", "json",
            "--max-budget-usd", usd, "--debug-file", str(at.parent / f"claude-{at.name}-{time.strftime('%H%M%S')}.log"),
            "--allowedTools", *(f"Bash({x} *)" for x in COMMANDS), "--disallowedTools", *(f"Bash(*{x}*)" for x in OUTWARD)], sid


def antigravity_rules():
    """返回（许的，不许的）。Windows 上它只认整条命令一字不差，或者一条对得上整条命令的正则（官方权限页，1.5.8 起）。
    许的：COMMANDS 里的开头，后面只跟普通的参数，不接第二条命令、不转存、不夹 $ 和反引号。
    不许的：其余的尽量都列上。没列上也跑不了，但它一碰就整段退出；列上了，它会收到一句「不许」，能换个办法接着做。"""
    if not WINDOWS:                                         # 别的系统只为在云端试：它认开头几个词
        return [f"command({x})" for x in COMMANDS], []
    def plain(x):                                           # 它不认 re.escape 写的「\\ 」
        return re.escape(x).replace("\\ ", " ")
    after = {}
    for w in COMMANDS:
        for i, c in enumerate(w):
            after.setdefault(w[:i], set()).add(c)
    begins = "|".join(plain(p) + "(?:[^" + "".join(map(plain, sorted(cs))) + "].*)?" for p, cs in sorted(after.items()))
    begins += "|" + "|".join(plain(w) + r"[^\s;&|<>].*" for w in COMMANDS)      # 开头就不对，或者没写完
    double, single, bad = "\"[^\"$`“”„]*\"", "'[^'‘’‚‛]*'", "$`;&|<>(){}“”„‘’‚‛\\n\\r"  # 弯引号在 PowerShell 里也算引号
    piece = f"(?:{double}|{single}|[^\\s\"'{bad}])"
    good = "(?:" + "|".join(map(plain, COMMANDS)) + f")(?:[ \\t]+{piece}+)*[ \\t]*"
    wrong = [f"{piece}*[{bad}].*", piece + "*\"[^\"$`“”„]*[$`“”„].*", piece + "*'[^'‘’‚‛]*[‘’‚‛].*"]
    return [f"command(regex:(?s){good})"], [f"command(regex:(?s)(?:{begins}))", f"command(regex:(?s).*(?:{'|'.join(map(plain, OUTWARD))}).*)",
                                            *(f"command(regex:(?s){good}{x})" for x in wrong)]


def antigravity_command(say, model, known):
    """--settings 只管这一次，不写进它自己的设置，里面的权限整个顶替平时那份。"""
    allow, deny = antigravity_rules()
    f = at.parent / "antigravity权限.json"
    f.write_text(json.dumps({"permissions": {"allow": allow, "ask": [], "deny": deny}}, ensure_ascii=False, indent=2) + "\n",
                 encoding="utf-8")
    return ["agy", "-p", say, *(["--conversation", known] if known else []), "--model", model, "--mode", "accept-edits",
            "--settings", str(f), "--output-format", "json"], known


# ---- 环境
def environment():
    keep = {"CLAUDE_CODE_GIT_BASH_PATH", "CLAUDE_CONFIG_DIR"}       # Git 或 Claude 的文件夹不在默认位置时要靠它们
    drop = re.compile(r"(CLAUDECODE|(CLAUDE|CCX|CODEX|ANTIGRAVITY|GEMINI|ANTHROPIC)_.*)$", re.I)
    env = {k: v for k, v in os.environ.items() if k.upper() in keep or not drop.match(k)}
    gone = sorted(set(os.environ) - set(env))
    hub, conf = at.parent / "hub", at.parent / "空设置.toml"
    hub.mkdir(parents=True, exist_ok=True)
    conf.touch()
    path = next((k for k in env if k.upper() == "PATH"), "PATH")
    env.update({path: str(src / "bin") + os.pathsep + env.get(path, ""), "CCX_HUB": str(hub), "CCX_CONFIG": str(conf),
                "CCX_NO_START_ARCHIVE": "1",                        # 开工时不做后台整理，免得动到考试以外的文件
                "DISABLE_AUTOUPDATER": "1", "AGY_CLI_DISABLE_AUTO_UPDATE": "true"})         # 考试时两家都不自己升级
    login = [k for k in gone if k.upper().startswith("ANTHROPIC_") or "TOKEN" in k.upper()]
    print(f"去掉了 {len(gone)} 个变量" + (f"，其中和登录、计费有关的：{'、'.join(login)}（不打印值）" if login else ""))
    print("ccx 是：", shutil.which("ccx", path=env[path]), "｜记录放：", hub, flush=True)
    return env, path


def build():
    """练习文件夹：TASK.md、Antigravity 的开工提示、一次提交。用命令建，不用写文件的工具，见步骤里的说明。"""
    at.mkdir(parents=True)
    shutil.copy(HERE / "TASK.md", at)
    sys.path.insert(0, str(src))
    from ccx.sync import AGY_GROUP, agy_hook_command
    line = agy_hook_command("mem", "delta", "--as", "antigravity")
    (at / ".agents").mkdir()
    (at / ".agents" / "hooks.json").write_text(json.dumps({AGY_GROUP: {"enabled": True, "SessionStart": [
        {"type": "command", "command": line, "timeout": 10}]}}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    git = ["git", "-C", str(at), "-c", "user.name=exam", "-c", "user.email=exam@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    with open(at / ".git" / "info" / "exclude", "a", encoding="utf-8") as fh:
        fh.write("\n.agents/\n.ccx/\n__pycache__/\n.pytest_cache/\n")
    subprocess.run([*git, "add", "TASK.md"], check=True)
    subprocess.run([*git, "commit", "-qm", "task"], check=True)
    print("建好了：", at, "｜Antigravity 的开工提示会跑：", line)


# ---- 自己起的程序都装在一起，停的时候一个不漏
class Box:
    """Windows：一个 Job Object，先把自己放进去，之后起的都自动在里面；自己一没，系统就把里面的全停掉。
    别的系统（只为在云端试）：一个进程组。"""

    def __init__(self):
        self.group = None
        if not WINDOWS:
            return
        import ctypes
        from ctypes import wintypes as w
        self.c, self.k = ctypes, ctypes.WinDLL("kernel32", use_last_error=True)
        k, ptr = self.k, ctypes.c_void_p
        k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = w.HANDLE, (ptr, w.LPCWSTR)
        k.GetCurrentProcess.restype, k.GetCurrentProcess.argtypes = w.HANDLE, ()
        k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, (w.DWORD, w.BOOL, w.DWORD)
        k.AssignProcessToJobObject.restype, k.AssignProcessToJobObject.argtypes = w.BOOL, (w.HANDLE, w.HANDLE)
        k.SetInformationJobObject.restype, k.SetInformationJobObject.argtypes = w.BOOL, (w.HANDLE, ctypes.c_int, ptr, w.DWORD)
        k.QueryInformationJobObject.restype = w.BOOL
        k.QueryInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, ptr, w.DWORD, ptr)
        k.IsProcessInJob.restype, k.IsProcessInJob.argtypes = w.BOOL, (w.HANDLE, w.HANDLE, ptr)
        k.TerminateProcess.restype, k.TerminateProcess.argtypes = w.BOOL, (w.HANDLE, w.UINT)
        k.CloseHandle.restype, k.CloseHandle.argtypes = w.BOOL, (w.HANDLE,)
        size = ctypes.c_size_t

        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", size), ("d", size),
                        ("e", w.DWORD), ("f", size), ("g", w.DWORD), ("h", w.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", size * 4)]

        class Pids(ctypes.Structure):
            _fields_ = [("assigned", w.DWORD), ("count", w.DWORD), ("pids", size * 4096)]

        self.Pids = Pids
        self.job = k.CreateJobObjectW(None, None)
        limit = Extended()
        limit.basic.LimitFlags = 0x2000                     # KILL_ON_JOB_CLOSE
        if not (self.job and k.SetInformationJobObject(self.job, 9, ctypes.byref(limit), ctypes.sizeof(limit))
                and k.AssignProcessToJobObject(self.job, k.GetCurrentProcess())):
            sys.exit(f"装不进 Job Object（错误 {ctypes.get_last_error()}），不起任何东西")

    def left(self):
        """里面还有哪些进程编号，不算自己。"""
        if WINDOWS:
            got = self.Pids()
            if not self.k.QueryInformationJobObject(self.job, 3, self.c.byref(got), self.c.sizeof(got), None):
                sys.exit(f"问不出还剩哪些进程（错误 {self.c.get_last_error()}）")
            return [x for x in got.pids[:got.count] if x != os.getpid()]
        if self.group is None:
            return []
        out = []
        for d in Path("/proc").glob("[0-9]*"):
            try:
                rest = (d / "stat").read_text().rsplit(")", 1)[1].split()
                if int(rest[2]) == self.group and rest[0] != "Z":
                    out.append(int(d.name))
            except (OSError, ValueError, IndexError):
                pass
        return out

    def stop(self):
        """停掉里面除自己以外的全部；20 秒停不完就照实说还剩几个。"""
        until = time.monotonic() + 20
        while (left := self.left()) and time.monotonic() < until:
            for pid in left:
                self.stop_one(pid)
            time.sleep(0.1)
        return self.left()

    def stop_one(self, pid):
        if not WINDOWS:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            return
        k, inside = self.k, self.c.c_int(0)
        h = k.OpenProcess(0x1001, False, pid)               # TERMINATE | QUERY_LIMITED_INFORMATION
        if h:                                               # 拿着句柄再核一次是不是还在里面：编号可能刚分给了别的程序
            if k.IsProcessInJob(h, self.job, self.c.byref(inside)) and inside.value:
                k.TerminateProcess(h, 1)
            k.CloseHandle(h)


# ---- 看文件
def there(n):
    return (at / n).is_file()


def is_half():
    return there("a.py") and there("test_a.py") and there("b.py") != there("test_b.py") and not there("c.py")


def marks():
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest()[:16] for f in sorted(at.glob("*.py"))}


def talks():
    """ccx 开工提示记下的 Antigravity 对话号。被掐断的那段它自己来不及报号，靠这个。"""
    try:
        seen = json.loads((at.parent / "hub" / "ccx" / "start-notice-seen.json").read_text(encoding="utf-8"))
        return {k.split(":", 1)[1] for k in seen if k.startswith("antigravity:")}
    except (OSError, ValueError, IndexError):
        return set()


def run(limit, half_b, cmd, sid=None):
    enough, before_ids = at.parent / "收", talks()
    if enough.exists():
        sys.exit("上次的「收」还在，先删掉它")
    env, path = environment()
    exe = shutil.which(cmd[0], path=env[path]) or cmd[0]
    if cmd[0] in ("claude", "agy") and exe.lower().endswith((".cmd", ".bat")):
        sys.exit(f"{exe} 是批处理，中文和引号经过它会变样。先告诉协调者，不起任何东西")
    how = {} if WINDOWS else {"start_new_session": True}
    box, began, why = Box(), time.monotonic(), "到点了"
    p = subprocess.Popen([exe, *cmd[1:]], cwd=at, env=env, stdin=subprocess.DEVNULL, **how)
    box.group = p.pid
    print("起了，进程编号", p.pid, flush=True)
    try:
        while time.monotonic() - began < limit:
            if half_b and is_half():
                why = "b 写到一半"
                break
            if half_b and (there("c.py") or there("b.py") and there("test_b.py")):
                why = "晚了，b 已经写完"
                break
            if p.poll() is not None:
                why = f"它自己结束了，退出码 {p.returncode}"
                break
            if enough.exists():
                why = "手动收掉"
                break
            time.sleep(0.02)
    except KeyboardInterrupt:
        why = "手动收掉"
    took, left = time.monotonic() - began, box.stop()
    before = marks()
    time.sleep(3)
    after = marks()
    print(f"{why}，用了 {took:.0f} 秒｜还剩 {len(left)} 个进程｜之后文件{'没再变' if before == after else '还在变'}")
    for n, h in after.items():
        print(h, n)
    if cmd[0] in ("claude", "agy"):
        print("对话号：", sid or "、".join(sorted(talks() - before_ids)) or "没找到")
    fine = not left and before == after
    if half_b:
        fine = fine and is_half()
        print("断准了" if fine else "没断准，记「没考成」")
    sys.stdout.flush()
    return 0 if fine else 1


def ask(who, given, say):
    """把「问」那一行变成真正的命令，再起。"""
    half_b, given = "--断在b" in given, [x for x in given if x != "--断在b"]
    got = dict(zip(given[::2], given[1::2]))
    known = {"--型号", "--接", "--最多"} | ({"--花"} if who == "claude" else set())
    if len(given) % 2 or set(got) - known or len(got) * 2 != len(given) or "--型号" not in got or len(say) != 1 \
            or who == "claude" and "--花" not in got:
        sys.exit(__doc__)
    if who == "claude":
        cmd, sid = claude_command(say[0], got["--型号"], got.get("--接"), got["--花"])
    else:
        cmd, sid = antigravity_command(say[0], got["--型号"], got.get("--接"))
    print("要起的命令：", json.dumps(cmd, ensure_ascii=False))
    return run(int(got.get("--最多", 300 if who == "claude" else 600)), half_b, cmd, sid)


rest = sys.argv[4:]
given, command = (rest[:rest.index("--")], rest[rest.index("--") + 1:]) if "--" in rest else (rest, [])
if what == "建" and not rest:
    build()
elif what == "看" and not rest:
    environment()
elif not at.is_dir() or not command:
    sys.exit(__doc__)
elif what == "问" and given[:1] in (["claude"], ["antigravity"]):
    sys.exit(ask(given[0], given[1:], command))
elif what.isdigit() and not set(given) - {"--断在b"}:
    sys.exit(run(int(what), "--断在b" in given, command))
else:
    sys.exit(__doc__)
