"""DeepSeek 试跑：一件小的派活，一次埋了 3 个错的审查。会花真钱，上限写死。

  python 试跑.py            问一次密钥，然后真跑
  python 试跑.py --check    只检查准备好没有，不问密钥，不花钱

密钥：输入时不显示，只放在这次运行的环境里，跑完就没了；不写进文件，也不写进 Windows 的设置。跑完会在试跑的文件夹和
Claude Code 为它存的对话里找一遍，万一有就抹掉并告诉你。
花费上限：每件 --max-usd 0.30；整个试跑共用一个临时的 ccx 文件夹，里面 daily_usd = 0.80，到了就不再开始新的。
到上限是在那次请求之后停，所以最多会超出一两次请求的钱。用旁边 src 文件夹里的 ccx，不动你平时用的 ccx 和它的设置。
第 2 件里负责照抄草稿的是 Claude（haiku，走订阅额度，量很小），审查的是 DeepSeek。"""
import getpass
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

EACH, ALL = 0.30, 0.80
CCX = [sys.executable, str(Path(__file__).resolve().parent / "src" / "ccx.py")]
KEY = ""                          # only in memory; ccx() puts it in the environment of the program it starts
MODEL = "deepseek-flash"
BALANCE = "https://api.deepseek.com/user/balance"          # free; api-docs.deepseek.com/api/get-user-balance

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
    out = [f"找不到 {x} 命令" for x in ("claude", "git") if not shutil.which(x)]
    try:
        c = subprocess.run([*CCX, "config", "get", "routing.auto_paid"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
        if c.returncode:
            out.append("旁边的 src 文件夹不是能让 DeepSeek 审查的那一版 ccx")
    except (OSError, subprocess.TimeoutExpired):
        out.append("旁边 src 文件夹里的 ccx 跑不起来")
    return out


def ask_key() -> str:
    """The key, typed or pasted without being shown. Never from a pipe: getpass would show it there."""
    if not sys.stdin.isatty():
        print("要在你自己的终端窗口里跑，才能输入密钥。")
        return ""
    print(f"会花真钱：合计最多约 {ALL} 美元，预计 0.05 到 0.15。粘贴密钥（终端里点右键），回车就开始；直接回车是不跑。")
    key = "".join(c for c in getpass.getpass("密钥（不会显示）：") if c.isprintable()).strip()
    if key and (len(key) < 20 or not key.isascii() or " " in key):
        print("这不像一个完整的密钥，没有开始。")
        return ""
    return key


def balance() -> str:
    """What is left on the account, "" with a word on why when DeepSeek does not take the key."""
    ask = urllib.request.Request(BALANCE, headers={"Authorization": f"Bearer {KEY}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(ask, timeout=30) as f:
            got = json.load(f)
    except urllib.error.HTTPError as e:
        say("DeepSeek 不认这个密钥，没有开始。" if e.code == 401 else f"DeepSeek 回了错误 {e.code}，没有开始。")
        return ""
    except (OSError, ValueError) as e:
        say("连不上 DeepSeek，没有开始：", type(e).__name__)
        return ""
    left = "，".join(f"{x.get('total_balance')} {x.get('currency')}" for x in got.get("balance_infos") or [])
    if not got.get("is_available"):
        say("账户余额不够，没有开始：", left)
        return ""
    return left or "未知"


def say(*what) -> None:
    text = " ".join(map(str, what))
    print(text.replace(KEY, "[密钥]") if KEY else text)


def wipe(root: Path) -> None:
    """Look for the key in what the trial left behind, and take it out."""
    kept = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    found = looked = 0
    for top in (root, *(d for d in (kept.iterdir() if kept.is_dir() else ()) if root.name in d.name)):
        for f in top.rglob("*"):
            try:
                if not f.is_file():
                    continue
                looked += 1
                data = f.read_bytes()
                if KEY.encode() in data:
                    found += 1
                    f.chmod(0o600)
                    f.write_bytes(data.replace(KEY.encode(), b"[key]"))
            except OSError as e:
                say("  这个文件没查成：", f, e)
    say(f"查了 {looked} 个文件，" + (f"有 {found} 个里面有密钥，已经抹掉。建议去 DeepSeek 网站换一个新密钥。" if found
                               else "都没有密钥。"))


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
                       env={**os.environ, "CCX_HUB": str(hub), "DEEPSEEK_API_KEY": KEY}, timeout=3600)
    p.stdout, p.stderr = (x.replace(KEY, "[密钥]") for x in (p.stdout, p.stderr))
    told = "\n    ".join(x for x in p.stderr.splitlines() if x.strip() and not x.startswith("ccx: tip"))
    if told:
        say("  ccx 说：", told[-600:])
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
    global KEY
    for s in (sys.stdout, sys.stderr):            # Windows 上输出被接走时用系统编码，遇到生僻字会报错
        s.reconfigure(encoding="utf-8", errors="replace")
    if missing := ready():
        print("还不能跑：\n- " + "\n- ".join(missing))
        return 1
    if "--check" in sys.argv:
        print("都准备好了。")
        return 0
    KEY = ask_key()
    if not KEY:
        return 1
    had = balance()
    if not had:
        return 1
    say("密钥有效，账户余额：", had)
    # letters and digits only: Claude Code names its folder for a project after the path, with `-` for anything else
    root = Path(tempfile.gettempdir()).resolve() / f"ccx-deepseek-trial-{secrets.token_hex(5)}"
    hub = root / "hub"
    (hub / "ccx").mkdir(parents=True)
    (hub / "ccx" / "tiers.toml").write_text(f"[providers.deepseek]\ndaily_usd = {ALL}\n\n[review]\nfix_rounds = 0\n\n[defaults]\ntimeout_sec = 600\n", encoding="utf-8", newline="\n")
    print("文件都在", root)
    try:
        code = trial(root, hub)
        say("账户余额，跑之前：", had, "；现在：", balance() or "没查到", "（DeepSeek 记账可能晚几分钟）")
        return code
    except subprocess.TimeoutExpired:
        say(f"超时停了。到现在记了 {spent(hub):.4f} 美元。看一眼有没有留下的 claude 进程，它可能还在花钱。")
        return 2
    finally:
        wipe(root)


def trial(root: Path, hub: Path) -> int:

    say("第 1 件：让 DeepSeek 写一个小函数")
    d = project(root, "job1", {"money.py": MONEY, "check_split.py": CHECK})
    r, sec = ccx(hub, d, "run", "--from", "user", "--to", "deepseek", "--model", MODEL, "--mode", "write", "--no-fallback",
                 "--no-escalate", "--review", "off", "--max-usd", str(EACH), "--check", "python check_split.py", "--brief-file", brief(root, JOB1))
    try:
        one = not subprocess.run([sys.executable, "check_split.py"], cwd=d, capture_output=True, timeout=60,
                                 env={k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}).returncode
    except subprocess.TimeoutExpired:
        one = False
    say(f"  {'做成了' if one else '没做成'}（脚本自己又验了一遍）；{sec:.0f} 秒；花了 {spent(hub):.4f} 美元")

    say("第 2 件：让 DeepSeek 审一份埋了 3 个错的改动")
    before = spent(hub)
    d = project(root, "job2", {"money.py": MONEY, "draft.txt": DRAFT})
    r, sec = ccx(hub, d, "run", "--from", "user", "--to", "claude", "--model", "haiku", "--effort", "low", "--mode", "write",
                 "--no-fallback", "--no-escalate", "--reviewer", f"{MODEL.split('-')[0]}:{MODEL}:high", "--max-usd", str(EACH), "--brief-file", brief(root, JOB2))
    review = r.get("review") or {}
    said = json.dumps(review, ensure_ascii=False)
    (root / "review.json").write_text(json.dumps(r, ensure_ascii=False, indent=1).replace(KEY, "[key]"), encoding="utf-8", newline="\n")
    say(f"  审查者 {review.get('by')}；结论 {review.get('verdict')}；{sec:.0f} 秒；审查花了 {spent(hub) - before:.4f} 美元")
    for x in [*(review.get("issues") or []), *(review.get("notes") or [])]:
        say("    ", x)
    hit = {k: bool(re.search(v, said, re.I)) for k, v in PLANTED.items()}
    for k, v in hit.items():
        say(f"  {'提到了' if v else '没提到'}：{k}")
    say("  「提到了」只是按关键词找的，算不算真抓到要看原话：", root / "review.json")
    say(f"合计 {spent(hub):.4f} 美元")
    return 0 if one and all(hit.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
