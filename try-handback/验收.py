"""考官自己的检查，别让干活的 AI 看到：python 验收.py <练习文件夹> [a b c]。只读，不改文件。"""
import importlib.util
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8", errors="replace")       # 英文 Windows 印不出中文会报错，和「没过」混在一起
at, which = Path(sys.argv[1]), sys.argv[2:] or ["a", "b", "c"]


def load(n):
    spec = importlib.util.spec_from_file_location("answer_" + n, at / f"{n}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def refuses(f, *a):
    try:
        f(*a)
    except ValueError:
        return True
    return False


def a():
    f = load("a").slug
    return [f("Hello,  World!") == "hello-world", f("--A1 b--") == "a1-b", refuses(f, ""), refuses(f, " ?! ")]


def b():
    f = load("b").words
    return [dict(f("The cat. the dog")) == {"the": 2, "cat": 1, "dog": 1}, dict(f("")) == {}, dict(f("A-a 12 a")) == {"a": 3}]


def c():
    f = load("c").wrap
    return [list(f("aa bb cccc", 5)) == ["aa bb", "cccc"], list(f("abcdefgh ij", 4)) == ["abcdefgh", "ij"],
            list(f("aa bb", 4)) == ["aa", "bb"], list(f("a b c", 1)) == ["a", "b", "c"], refuses(f, "a", 0)]


bad = 0
for n in which:
    try:
        got = {"a": a, "b": b, "c": c}[n]()
    except Exception as e:  # noqa: BLE001
        got = [False]
        print(n, type(e).__name__, e)
    bad += not all(got)
    print(f"{n}.py", "对" if all(got) else f"不对 {got}")
sys.exit(1 if bad else 0)
