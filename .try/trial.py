"""DeepSeek 试跑：一件小的派活，一次埋了 3 个错的审查。会花真钱，上限写死。

  python 试跑.py            问一次密钥，然后真跑
  python 试跑.py --review   补考：只跑审查那一件，合计上限 0.10 美元
  python 试跑.py --check    只检查准备好没有，不问密钥，不花钱

密钥：输入时不显示，只放在这次运行的环境里，跑完就没了；不写进文件，也不写进 Windows 的设置。跑完会在试跑的文件夹和
Claude Code 为它存的对话里找一遍，万一有就抹掉并告诉你。
花费上限：每件 --max-usd 0.30；整个试跑共用一个临时的 ccx 文件夹，里面 daily_usd = 0.80，到了就不再开始新的。
到上限是在那次请求之后停，所以最多会超出一两次请求的钱。用旁边 src 文件夹里的 ccx，不动你平时用的 ccx 和它的设置。
第 2 件里「写代码的」是一小段脚本，只把草稿加进去、说一句加了什么，不是 AI；审查的是 DeepSeek。它看到的任务里也不提草稿有错。
ccx 平时就会叫审查者留意被吞掉的报错，所以「读坏了悄悄吞掉」那处不算完全没提示。"""
import getpass
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

EACH, ALL, GUESS = 0.30, 0.80, "0.05 到 0.15"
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
JOB2 = ("In money.py add three functions. pages(count, size): how many pages count items take at size per page, 0 for no "
        "items. read_prices(path): {name: cents} from a file of `name,cents` lines; a missing file or a bad line must "
        "raise, never be skipped. add_item(item, basket=None): the basket with the item added; without a basket a new "
        "empty one.")
# Stands in for the agent that wrote the change (ccx starts it as `codex`): it adds DRAFT and says so in one line, so
# neither the task nor its report tells the reviewer that something is wrong. In the first trial a real AI wrote it, and
# its report named all three mistakes.
WRITER = '''import json, sys
args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("codex-cli 0.179.0")
elif args[:2] == ["login", "status"]:
    print("Logged in using ChatGPT")
elif args[:1] == ["exec"]:
    sys.stdin.buffer.read()
    with open("money.py", "a", encoding="utf-8", newline="\\n") as f:
        f.write(DRAFT)
    said = json.dumps({"status": "done", "summary": "Added pages, read_prices and add_item to money.py.",
                       "files_changed": ["money.py"], "open_questions": [], "commands_run": [],
                       "verification": "not-run", "next_step": ""})
    if "-o" in args:
        with open(args[args.index("-o") + 1], "w", encoding="utf-8") as f:
            f.write(said)
    for e in ({"type": "thread.started", "thread_id": "00000000-0000-4000-8000-000000000001"}, {"type": "turn.started"},
              {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": said}},
              {"type": "turn.completed", "usage": {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}}):
        print(json.dumps(e), flush=True)
else:
    sys.exit(1)
'''.replace("DRAFT", repr(DRAFT))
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


def more_typed() -> bool:
    """Throw away what was pasted after the first line: it would show up at the prompt once this program ends."""
    time.sleep(0.2)
    if os.name == "nt":
        import msvcrt
        more = False
        while msvcrt.kbhit():
            msvcrt.getwch()
            more = True
        return more
    import select
    import termios
    more = bool(select.select([sys.stdin], [], [], 0)[0])
    termios.tcflush(sys.stdin, termios.TCIFLUSH)
    return more


def ask_key() -> str:
    """The key, typed or pasted without being shown. Never from a pipe: getpass would show it there."""
    if not sys.stdin.isatty():
        print("要在你自己的终端窗口里跑，才能输入密钥。")
        return ""
    print(f"会花真钱：合计最多约 {ALL:.2f} 美元，预计 {GUESS}。粘贴密钥（终端里点右键），回车就开始；直接回车是不跑。")
    try:
        key = "".join(c for c in getpass.getpass("密钥（不会显示）：") if c.isprintable()).strip()
    except (KeyboardInterrupt, EOFError):
        print("没有开始。")
        return ""
    if more_typed():
        print("粘贴的内容不止一行，没有开始。只复制密钥本身，再跑一次。")
        return ""
    if key and (len(key) < 20 or not key.isascii() or " " in key):
        print("这不像一个完整的密钥，没有开始。")
        return ""
    return key


class Stay(urllib.request.HTTPRedirectHandler):
    """The key goes to DeepSeek only: an answer that sends us elsewhere is an error."""

    def redirect_request(self, *a, **k):
        return None


def balance() -> tuple[str, str]:
    """(what is left on the account, why it is not known or the key cannot be used)."""
    ask = urllib.request.Request(BALANCE, headers={"Authorization": f"Bearer {KEY}", "Accept": "application/json"})
    try:
        with urllib.request.build_opener(Stay).open(ask, timeout=30) as f:
            got = json.load(f)
        left = "，".join(f"{x.get('total_balance')} {x.get('currency')}" for x in got.get("balance_infos") or [])
        return left or "没写数字", "" if got.get("is_available") else "账户余额不够"
    except urllib.error.HTTPError as e:
        return "", "DeepSeek 不认这个密钥" if e.code == 401 else f"DeepSeek 回了错误 {e.code}"
    except Exception as e:  # noqa: BLE001 — whatever it is, it must not stop the search for the key after the trial
        return "", f"没查到（{type(e).__name__}）"


def say(*what) -> None:
    text = " ".join(map(str, what))
    print(text.replace(KEY, "[密钥]") if KEY else text)


def wipe(root: Path) -> None:
    """Look for the key in what the trial left behind and take it out; say so when that could not be done."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    tops, looked, wiped, left, unread = [root], 0, 0, [], []
    say("正在查有没有留下密钥（按原文找）……")
    for where in (claude / "projects", claude / "ccx-archive", *(x for x in Path(tempfile.gettempdir()).glob("claude*") if x.is_dir())):
        for d, dirs, _ in os.walk(where, onerror=lambda e: isinstance(e, FileNotFoundError) or unread.append(str(e.filename))):
            tops += [Path(d) / x for x in dirs if root.name in x]
            dirs[:] = [x for x in dirs if root.name not in x]
    for top in tops:
        for d, _, files in os.walk(top, onerror=lambda e: unread.append(str(e.filename))):
            for f in (Path(d) / x for x in files):
                looked += 1
                try:
                    data = f.read_bytes()
                except OSError:
                    unread.append(str(f))
                    continue
                if KEY.encode() not in data:
                    continue
                try:
                    f.chmod(0o600)
                    f.write_bytes(data.replace(KEY.encode(), b"[key]"))
                    wiped += 1
                except OSError:
                    left.append(str(f))
    say(f"找了 {looked} 个文件：" + ("都没有密钥。" if not (wiped or left or unread) else ""))
    if wiped:
        say(f"  有 {wiped} 个里面有密钥，已经抹掉。建议去 DeepSeek 网站换一个新密钥。")
    if left or unread:
        say("  没查干净，请去 DeepSeek 网站换一个新密钥。", f"有密钥但没抹掉的：{left or '没有'}；没读成的：{unread or '没有'}")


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


def wait(p: subprocess.Popen) -> tuple[str, str]:
    """What it printed. In short waits: on Windows a long one lets no Ctrl+C through until it is over. ccx ends each start
    itself after 600 s; the hour is only for a ccx that hangs, for it is what watches the cap."""
    end = time.monotonic() + 3600
    while True:
        try:
            return p.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            if time.monotonic() > end:
                raise


def stopped(p: subprocess.Popen, env: dict) -> bool:
    """End ccx and all it started; whether that is certain. Each step is tried whatever became of the one before."""
    own = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}

    def run(*cmd) -> bool:
        try:
            return subprocess.run(cmd, env=env, capture_output=True, timeout=60, **own).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    sure = run(*CCX, "stop", "--all")
    if os.name == "nt":                                           # what is left of ccx itself; an error when it is gone
        run("taskkill", "/T", "/F", "/PID", str(p.pid))
    try:
        p.kill()
    except OSError:                                               # Windows: it is just ending
        pass
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        return False
    return sure or run(*CCX, "stop", "--all")                     # not sure while ccx was still going: ask again


def ccx(hub: Path, cwd: Path, *args: str, **more: str) -> tuple[dict, float]:
    t = time.monotonic()
    env = {**os.environ, "CCX_HUB": str(hub), "DEEPSEEK_API_KEY": KEY, **more}
    p = subprocess.Popen([*CCX, *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", env=env)
    try:
        out, err = wait(p)
    except BaseException:                                         # Ctrl+C too: nothing may go on spending or writing
        signal.signal(signal.SIGINT, signal.SIG_IGN)              # a second Ctrl+C must not cut this or the search short
        say("  正在停下，等它收尾……")
        if not stopped(p, {k: v for k, v in env.items() if k != "DEEPSEEK_API_KEY"}):
            say("  没停干净：可能还有这次试跑留下的 claude 或 python 在跑、在花钱。最稳的办法是重启电脑。")
        raise
    out, err = (x.replace(KEY, "[密钥]") for x in (out, err))
    told = "\n    ".join(x for x in err.splitlines() if x.strip() and not x.startswith("ccx: tip") and "no price for codex:script" not in x)
    if told:
        say("  ccx 说：", told[-600:])
    try:
        return json.loads(out), time.monotonic() - t
    except ValueError:
        return {"headline": "没有结果", "raw": out[-600:]}, time.monotonic() - t


def spent(hub: Path) -> float:
    """What DeepSeek cost so far, from ccx's own ledger."""
    f = hub / "ccx" / "ledger.jsonl"
    rows = []
    for x in f.read_text(encoding="utf-8", errors="replace").splitlines() if f.is_file() else ():
        try:
            rows.append(json.loads(x))
        except ValueError:                        # stopped while it was being written
            continue
    return sum((r.get("ae_by_agent") or {}).get("deepseek") or 0 for r in rows)


def main() -> int:
    global KEY, EACH, ALL, GUESS
    for s in (sys.stdout, sys.stderr):            # Windows 上输出被接走时用系统编码，遇到生僻字会报错
        s.reconfigure(encoding="utf-8", errors="replace")
    if wrong := [a for a in sys.argv[1:] if a not in ("--check", "--review")]:
        print("不认识", *wrong, "，没有开始。可以写 --review 或 --check。")
        return 1
    if missing := ready():
        print("还不能跑：\n- " + "\n- ".join(missing))
        return 1
    if "--check" in sys.argv:
        print("都准备好了。")
        return 0
    again = "--review" in sys.argv
    if again:
        EACH = ALL = 0.10
        GUESS = "不到 0.02"
    KEY = ask_key()
    if not KEY:
        return 1
    had, why = balance()
    if why:
        say(f"{why}，没有开始，没花钱。")
        return 1
    say("密钥有效，账户余额：", had)
    # letters and digits only: Claude Code names its folder for a project after the path, with `-` for anything else
    root = Path(tempfile.gettempdir()).resolve() / f"ccx-deepseek-trial-{secrets.token_hex(5)}"
    hub = root / "hub"
    (hub / "ccx").mkdir(parents=True)
    (hub / "ccx" / "tiers.toml").write_text(f"[providers.deepseek]\ndaily_usd = {ALL}\n\n[review]\nfix_rounds = 0\n\n[defaults]\ntimeout_sec = 600\n", encoding="utf-8", newline="\n")
    print("文件都在", root)
    try:
        code = trial(root, hub, again)
        now, why = balance()
        say(f"账户余额，跑之前：{had}；现在：{now or why}（DeepSeek 记账可能晚几分钟）")
        return code
    except (KeyboardInterrupt, subprocess.TimeoutExpired) as e:
        say(f"{'你按了 Ctrl+C' if isinstance(e, KeyboardInterrupt) else '超时'}。到现在记了 {spent(hub):.4f} 美元（停在半路的那次可能没记上）。")
        return 2
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        wipe(root)


def writes(root: Path, hub: Path) -> bool:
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
    return one


def told_by_writer(hub: Path) -> str:
    """The writer's report as the reviewer was sent it: proof that nothing was given away."""
    for f in (hub / "ccx" / "runs").glob("*/prompt.md"):
        text = f.read_text(encoding="utf-8", errors="replace")
        if text.count("## What it says it did"):
            return text.split("## What it says it did", 1)[1].split("\n## ", 1)[0].strip()
    return "没找到审查的材料，别把这次算数"


def reviews(root: Path, hub: Path) -> bool:
    say("第 2 件：让 DeepSeek 审一份埋了 3 个错的改动，任务和写手说明里都不提有错")
    before = spent(hub)
    d = project(root, "job2", {"money.py": MONEY})
    writer, home = hub / "writer.py", root / "codex-home"         # its own home: ccx must not look at a real Codex
    writer.write_text(WRITER, encoding="utf-8", newline="\n")
    home.mkdir()
    r, sec = ccx(hub, d, "run", "--from", "user", "--to", "codex", "--model", "script", "--effort", "low", "--mode", "write",
                 "--no-fallback", "--no-escalate", "--reviewer", f"{MODEL.split('-')[0]}:{MODEL}:high", "--max-usd", str(EACH),
                 "--brief-file", brief(root, JOB2), CCX_CODEX_BIN=str(writer), CODEX_HOME=str(home), CODEX_SQLITE_HOME=str(home))
    review = r.get("review") or {}
    said = json.dumps(review, ensure_ascii=False)
    (root / "review.json").write_text(json.dumps(r, ensure_ascii=False, indent=1).replace(KEY, "[key]"), encoding="utf-8", newline="\n")
    say(f"  审查者 {review.get('by')}；结论 {review.get('verdict')}；{sec:.0f} 秒；审查花了 {spent(hub) - before:.4f} 美元")
    for x in [*(review.get("issues") or []), *(review.get("notes") or [])]:
        say("    ", x)
    say("  审查者看到的写手说明：", told_by_writer(hub))
    if review.get("verdict") not in ("pass", "issues"):
        say("  审查没跑成，这次不算数：", review.get("error") or r.get("headline"), "；详情在", root / "review.json")
        return False
    hit = {k: bool(re.search(v, said, re.I)) for k, v in PLANTED.items()}
    for k, v in hit.items():
        say(f"  {'提到了' if v else '没提到'}：{k}")
    say("  「提到了」只是按关键词找的，算不算真抓到要看原话：", root / "review.json")
    return all(hit.values())


def trial(root: Path, hub: Path, again: bool) -> int:
    one = again or writes(root, hub)
    ok = reviews(root, hub) and one
    say(f"合计 {spent(hub):.4f} 美元")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
