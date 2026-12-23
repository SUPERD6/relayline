"""起.py 先对假程序试一遍：python 试起.py <relayline 源码>。不启动 AI，不花额度，约 1 分钟，只写临时文件夹。

假程序按顺序写 a.py、test_a.py、b.py……，再带一个不停改 a.py 的子进程，好看出有没有漏停的。有一条不对，退出码 1，先别开考。
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if len(sys.argv) != 2:
    sys.exit(__doc__)
SRC, START = Path(sys.argv[1]).resolve(), Path(__file__).resolve().parent / "起.py"
FAKE = '''
import subprocess, sys, time
from pathlib import Path
at, mode, names = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split(",")
if mode == "beat":                                   # 不停改一个文件，直到被停掉
    while True:
        (at / "beat.py").write_text(f"x = {time.time()}")
        time.sleep(0.1)
if mode == "middle":                                 # 中间那层：起了下一层就退出
    subprocess.Popen([sys.executable, __file__, str(at), "beat", "x"]); sys.exit()
if mode in ("child", "orphan", "leave"):
    subprocess.Popen([sys.executable, __file__, str(at), "beat" if mode == "child" else "middle", "x"])
for n in names:
    at_once = n.endswith("!")
    (at / n.rstrip("!")).write_text("x = 1")
    if not at_once: time.sleep(1)
if mode != "leave": time.sleep(60)
'''
bad = 0


def case(title, mode, names, want, *opts, limit=15, kill=False, outside=()):
    """want：（退出码，输出里要有的字）。kill：半路强行结束 起.py 自己。"""
    global bad
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as top:
        at, fake = Path(top) / "练习", Path(top) / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        base = [sys.executable, str(START), str(at), str(SRC)]
        subprocess.run([*base, "建"], check=True, capture_output=True)
        p = subprocess.Popen([*base, str(limit), *opts, "--", sys.executable, str(fake), str(at), mode, names],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if kill:
            time.sleep(4)
            p.kill()
        out = p.communicate()[0].decode("utf-8", "replace")
        beat = at / "beat.py"
        time.sleep(1)
        one = beat.read_text() if beat.exists() else ""
        time.sleep(1)
        two = beat.read_text() if beat.exists() else ""
        ran = beat.exists() or mode == "plain"           # 子进程真的跑过，这条才算考到
        ok = ran and one == two and (kill or p.returncode == want[0] and want[1] in out)
        bad += not ok
        print("对  " if ok else "不对", title, "" if ok else f"｜退出码 {p.returncode}｜子进程{'跑过' if ran else '没跑起来'}，"
              f"{'停了' if one == two else '还在跑'}\n{out}", flush=True)


HALF = "a.py,test_a.py,b.py,test_b.py,c.py"
case("写到一半就停，子进程也停", "child", HALF, (0, "断准了"), "--断在b")
case("同上，另开窗口", "child", HALF, (0, "断准了"), "--断在b", "--窗口")
case("中间那层先退出，下面的也停", "orphan", HALF, (0, "断准了"), "--断在b")
case("同上，另开窗口", "orphan", HALF, (0, "断准了"), "--断在b", "--窗口")
case("测试先写也认得", "plain", "a.py,test_a.py,test_b.py,b.py", (0, "断准了"), "--断在b")
case("断晚了要说没考成", "child", "a.py,test_a.py,b.py!,test_b.py", (1, "没断准"), "--断在b")
case("到点还没写到 b，也停", "child", "a.py", (1, "没断准"), "--断在b", limit=4)
case("不掐断，到点就停", "orphan", "a.py", (0, "到点了"), limit=4)
case("它自己结束了，留下的也停", "leave", "a.py", (0, "它自己结束了"))
if os.name == "nt":
    case("起.py 自己被强行结束，下面的跟着停", "orphan", HALF, (0, ""), "--窗口", kill=True)
    case("同上，不开窗口", "orphan", HALF, (0, ""), kill=True)
print(f"没过 {bad} 条")
sys.exit(1 if bad else 0)
