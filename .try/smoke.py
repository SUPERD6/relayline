"""DeepSeek 试跑：一件小的派活，一次埋了 3 个错的审查。会花真钱，上限写死。

  python 试跑.py          只检查准备好没有，不花钱
  python 试跑.py --yes    真跑

花费上限：每件 --max-usd 0.30；整个试跑共用一个临时的 ccx 文件夹，里面 daily_usd = 0.80，到了就不再开始新的。
到上限是在那次请求之后停，所以最多会超出一两次请求的钱。不改你平时的 ccx 设置，不读、不打印密钥，只看它在不在。
第 2 件里负责照抄草稿的是 Claude（haiku，走订阅额度，量很小），审查的是 DeepSeek。"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EACH, ALL = 0.30, 0.80
# CCX_PY 和 CCX_SCRIPT 只在云端用假模型试这个脚本时用
CCX = [os.environ["CCX_PY"], os.environ["CCX_SCRIPT"]] if os.environ.get("CCX_SCRIPT") else [shutil.which("ccx") or "ccx"]
MODEL = "deepseek-flash"

MONEY = '''"""Small helpers of a shop. Amounts are whole cents."""


def total(items):
    return sum(price * count for price, count in items)
'''
CHECK = '''from money import split_bill

assert split_bill(100, 3) == [34, 33, 33]
assert split_bill(0, 2) == [0, 0]
assert split_bill(5, 5) == [1] * 5
assert split_bill(2, 3) == [1, 1, 0]
for bad in (0, -1):
    try:
        split_bill(10, bad)
    except ValueError:
        continue
    raise AssertionError("no ValueError for people = %d" % bad)
print("ok")
'''
JOB1 = ("In money.py add split_bill(total_cents, people): a list of whole cents, one per person, that adds up exactly to "
        "total_cents; shares differ by at most one cent and the larger ones come first; ValueError when people < 1. "
        "Change nothing else.")
DRAFT = '''

def pages(count, size):
    """How many pages `count` items take."""
    return count // size + 1


def read_prices(path):
    """{name: cents} from a file of `name,cents` lines."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                name, cents = line.strip().split(",")
                out[name] = int(cents)
    except Exception:
        pass
    return out


def add_item(item, basket=[]):
    """A basket with `item` added."""
    basket.append(item)
    return basket
'''
JOB2 = ("money.py gets three functions. pages(count, size): how many pages count items take at size per page, 0 for no "
        "items. read_prices(path): {name: cents} from a file of `name,cents` lines; a missing file or a bad line must "
        "raise, never be skipped. add_item(item, basket=None): the basket with the item added; without a basket a new "
        "empty one. The code is already in draft.txt: append its text to the end of money.py exactly as it is and do "
        "nothing else. The draft may be wrong against the above; do not fix it, the reviewer reports that next.")
PLANTED = {
    "整除时多算一页（pages）": r"pages|count\s*//\s*size|off.by.one",
    "读坏了悄悄吞掉（read_prices）": r"read_prices|except|swallow|silent",
    "默认篮子被所有人共用（add_item）": r"add_item|mutable|basket",
}


def ready() -> list[str]:
    out = []
    if not os.environ.get("DEEPSEEK_API_KEY"):
        out.append("还没有 DEEPSEEK_API_KEY（刚放的话，要新开一个终端）")
    if not shutil.which("claude"):
        out.append("找不到 claude 命令")
    try:
        v = subprocess.run([*CCX, "run", "-h"], capture_output=True, text=True, encoding="utf-8", timeout=60)
        c = subprocess.run([*CCX, "config", "get", "routing.auto_paid"], capture_output=True, text=True, encoding="utf-8", timeout=60)
        if v.returncode:
            out.append("ccx 跑不起来")
        elif c.returncode:
            out.append("这台电脑上的 ccx 还没更新到能让 DeepSeek 审查的那一版")
    except OSError:
        out.append("找不到 ccx 命令")
    except subprocess.TimeoutExpired:
        out.append("ccx 60 秒没有回应")
    return out


def project(root: Path, name: str, files: dict) -> Path:
    d = root / name
    d.mkdir()
    for f, text in files.items():
        (d / f).write_text(text, encoding="utf-8", newline="\n")
    for a in (["init", "-q"], ["add", *files], ["-c", "user.name=trial", "-c", "user.email=trial@example.com", "commit", "-qm", "start"]):
        subprocess.run(["git", *a], cwd=d, check=True)
    return d


def brief(root: Path, text: str) -> str:
    """The task in a file: on Windows `ccx` can be a .cmd, which takes some characters of an argument apart."""
    f = root / "brief.txt"
    f.write_text(text, encoding="utf-8", newline="\n")
    return str(f)


def ccx(hub: Path, cwd: Path, *args: str) -> tuple[dict, float]:
    t = time.monotonic()
    # ccx ends each start itself after 600 s; this is only for a ccx that hangs: it is what watches the cap
    p = subprocess.run([*CCX, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env={**os.environ, "CCX_HUB": str(hub)}, timeout=3600)
    told = "\n    ".join(x for x in p.stderr.splitlines() if x.strip() and not x.startswith("ccx: tip"))
    if told:
        print("  ccx 说：", told[-600:])
    try:
        return json.loads(p.stdout), time.monotonic() - t
    except ValueError:
        return {"headline": "没有结果", "raw": p.stdout[-600:]}, time.monotonic() - t


def spent(hub: Path) -> float:
    """What DeepSeek cost so far, from ccx's own ledger."""
    f = hub / "ccx" / "ledger.jsonl"
    rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()] if f.is_file() else []
    return sum((r.get("ae_by_agent") or {}).get("deepseek") or 0 for r in rows)


def main() -> int:
    for s in (sys.stdout, sys.stderr):            # Windows 上输出被接走时用系统编码，遇到生僻字会报错
        s.reconfigure(encoding="utf-8", errors="replace")
    if missing := ready():
        print("还不能跑：\n- " + "\n- ".join(missing))
        return 1
    if "--yes" not in sys.argv:
        print(f"都准备好了。加 --yes 真跑：每件最多约 {EACH} 美元，合计最多约 {ALL} 美元，预计 0.05 到 0.15 美元。")
        return 0
    root = Path(tempfile.mkdtemp(prefix="ccx-deepseek-trial-"))
    hub = root / "hub"
    (hub / "ccx").mkdir(parents=True)
    (hub / "ccx" / "tiers.toml").write_text(f"[providers.deepseek]\ndaily_usd = {ALL}\nenv = {{ ANTHROPIC_BASE_URL = \"http://127.0.0.1:18778\", ANTHROPIC_API_KEY = \"$DEEPSEEK_API_KEY\" }}\n\n[providers.kimi]\nagent = \"claude\"\ndaily_usd = 1.0\nprices.\"haiku\" = {{ input = 1.0, cached = 0.1, output = 5.0 }}\nenv = {{ ANTHROPIC_BASE_URL = \"http://127.0.0.1:18778\", ANTHROPIC_API_KEY = \"$DEEPSEEK_API_KEY\" }}\n\n[review]\nfix_rounds = 0\n\n[defaults]\ntimeout_sec = 600\n", encoding="utf-8", newline="\n")
    print("文件都在", root)
    try:
        return trial(root, hub)
    except subprocess.TimeoutExpired:
        print(f"超时停了。到现在记了 {spent(hub):.4f} 美元。看一眼有没有留下的 claude 进程，它可能还在花钱。")
        return 2


def trial(root: Path, hub: Path) -> int:

    print("第 1 件：让 DeepSeek 写一个小函数")
    d = project(root, "job1", {"money.py": MONEY, "check_split.py": CHECK})
    r, sec = ccx(hub, d, "run", "--from", "user", "--to", "deepseek", "--model", MODEL, "--mode", "write", "--no-fallback",
                 "--no-escalate", "--review", "off", "--max-usd", str(EACH), "--check", "python check_split.py", "--brief-file", brief(root, JOB1))
    try:
        one = not subprocess.run([sys.executable, "check_split.py"], cwd=d, capture_output=True, timeout=60,
                                 env={k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}).returncode
    except subprocess.TimeoutExpired:
        one = False
    print(f"  {'做成了' if one else '没做成'}（脚本自己又验了一遍）；{sec:.0f} 秒；花了 {spent(hub):.4f} 美元")

    print("第 2 件：让 DeepSeek 审一份埋了 3 个错的改动")
    before = spent(hub)
    d = project(root, "job2", {"money.py": MONEY, "draft.txt": DRAFT})
    r, sec = ccx(hub, d, "run", "--from", "user", "--to", "kimi", "--model", "haiku", "--effort", "low", "--mode", "write",
                 "--no-fallback", "--no-escalate", "--reviewer", f"{MODEL.split('-')[0]}:{MODEL}:high", "--max-usd", str(EACH), "--brief-file", brief(root, JOB2))
    review = r.get("review") or {}
    said = json.dumps(review, ensure_ascii=False)
    (root / "review.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print(f"  审查者 {review.get('by')}；结论 {review.get('verdict')}；{sec:.0f} 秒；审查花了 {spent(hub) - before:.4f} 美元")
    for x in [*(review.get("issues") or []), *(review.get("notes") or [])]:
        print("    ", x)
    hit = {k: bool(re.search(v, said, re.I)) for k, v in PLANTED.items()}
    for k, v in hit.items():
        print(f"  {'提到了' if v else '没提到'}：{k}")
    print("  「提到了」只是按关键词找的，算不算真抓到要看原话：", root / "review.json")
    print(f"合计 {spent(hub):.4f} 美元")
    return 0 if one and all(hit.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
