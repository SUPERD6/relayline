"""起一段，到点就停；第 1 段还负责在写到一半时掐断。只停它自己起的程序。

    python 起.py <练习文件夹> <relayline 源码> 建                       建练习文件夹（要还没有）
    python 起.py <练习文件夹> <relayline 源码> 看                       只看环境，不起东西
    python 起.py <练习文件夹> <relayline 源码> <最多几秒> [--断在b] [--窗口] -- <要起的命令…>

- 环境：记录放 <练习文件夹 的上一层>\\hub，ccx 设置用空的，PATH 最前面是这份源码的 bin，去掉从外面的 AI 带进来的变量。
- --断在b：b 这件写了一半（b.py、test_b.py 只有一个，还没有 c.py）就停。断准了退出码 0，没断准 1（记「没考成」）。
- --窗口：另开一个窗口，最小化。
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
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE, WINDOWS = Path(__file__).resolve().parent, os.name == "nt"
if len(sys.argv) < 4:
    sys.exit(__doc__)
at, src, what = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]
if not (src / "bin").is_dir():
    sys.exit(__doc__)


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
                "CCX_NO_START_ARCHIVE": "1"})                       # 开工时不做后台整理，免得动到考试以外的文件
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
        if h:                                               # 拿着句柄再核一次是不是还在里面：编号可能刚换了主人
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


def run(limit, opts, cmd):
    half_b, window, enough = "--断在b" in opts, "--窗口" in opts, at.parent / "收"
    if enough.exists():
        sys.exit("上次的「收」还在，先删掉它")
    env, path = environment()
    exe = shutil.which(cmd[0], path=env[path]) or cmd[0]
    how = {} if WINDOWS else {"start_new_session": True}
    if window and WINDOWS:
        si = subprocess.STARTUPINFO()
        si.dwFlags, si.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 7        # 最小化，不抢焦点
        how = {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": si}
    if not window:
        how["stdin"] = subprocess.DEVNULL
    box, began, why = Box(), time.monotonic(), "到点了"
    p = subprocess.Popen([exe, *cmd[1:]], cwd=at, env=env, **how)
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
    fine = not left and before == after
    if half_b:
        fine = fine and is_half()
        print("断准了" if fine else "没断准，记「没考成」")
    sys.stdout.flush()
    return 0 if fine else 1


if what == "建" and len(sys.argv) == 4:
    build()
elif what == "看" and len(sys.argv) == 4:
    environment()
elif "--" in sys.argv[4:] and what.isdigit():
    cut = sys.argv.index("--")
    given, command = sys.argv[4:cut], sys.argv[cut + 1:]
    if not command or not at.is_dir() or set(given) - {"--断在b", "--窗口"}:
        sys.exit(__doc__)
    sys.exit(run(int(what), given, command))
else:
    sys.exit(__doc__)
