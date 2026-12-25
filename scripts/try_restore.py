"""真机小试：把一个 ccx 备份包还原到新的临时文件夹，看还得全不全。不碰真的 ccx 数据，不花额度。
用法见同一处的「还原-步骤.md」。

  python 还原一次.py try   <ccx 代码文件夹> <试用文件夹（要还不存在）> [备份包，不写就用最新的升级备份]
  python 还原一次.py clean <试用文件夹>       删掉试用文件夹（只删这个小程序自己建的）
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

MINE = "ccx-restore-trial.txt"
KEEP = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "LANG"}
bad = []


def says(ok, text):
    print("通过" if ok else "没过", text, flush=True)
    if not ok:
        bad.append(text)


def digest(f):
    h = hashlib.sha256()
    with open(f, "rb") as x:
        while part := x.read(1 << 20):
            h.update(part)
    return h.hexdigest()


def looks(hub, more):
    """真的那份现在什么样：备份管的那些文件逐个算校验值，别的只看大小和时间。只读。"""
    out = {}
    for at, folders, names in os.walk(hub):
        folders[:] = [d for d in folders if not os.path.islink(os.path.join(at, d))]
        for n in names:
            f = Path(at, n)
            try:
                s = f.stat()
                name = f.relative_to(hub).as_posix()
                out[name] = (s.st_size, s.st_mtime_ns, digest(f) if name in more else "")
            except OSError:
                out[str(f)] = "读不到"
    return out


def stop(text):
    print("停：" + text)
    sys.exit(2)


def go(code, base, pack):
    code, base = Path(code).resolve(), Path(base).resolve()
    if os.environ.get("CCX_DEPTH", "0") != "0" or os.environ.get("CCX_RUN_ID"):
        stop("这是 ccx 派出来的子 AI 在跑，请在平时的会话或终端里跑")
    if not (code / "ccx.py").is_file():
        stop(f"{code} 里没有 ccx.py")
    if os.path.lexists(base):
        stop(f"{base} 已经有了，换一个还不存在的文件夹")
    if not (code / "ccx" / "backup.py").is_file():
        stop("这份 ccx 还没有备份功能")
    quiet = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    r = subprocess.run([sys.executable, "-c", "from ccx.config import paths; print(paths().hub.resolve())"], cwd=code, env=quiet,
                       capture_output=True, text=True, encoding="utf-8")
    hub = Path(r.stdout.strip() or ".")
    if r.returncode or not (hub / "ccx").is_dir():
        stop("找不到真的 ccx 数据文件夹：" + r.stderr[-500:])
    if base.is_relative_to(hub) or hub.is_relative_to(base) or base.is_relative_to(code):
        stop("试用文件夹不能放在真的数据文件夹或代码文件夹里")
    if not pack:
        found = sorted((hub / "ccx" / "backups").glob("ccx-*-upgrade*.zip"), key=lambda f: f.stat().st_mtime)
        if not found:
            stop("没有升级备份包")
        pack = found[-1]
    pack = Path(pack).resolve()
    with zipfile.ZipFile(pack) as z:
        inside = {n.removeprefix("files/"): n for n in z.namelist() if n.startswith("files/") and not n.endswith("/")}
    print(f"备份包：{pack.name}，{len(inside)} 个文件，{pack.stat().st_size / (1 << 20):.1f} MB")
    print("真的数据文件夹（只读）：", hub)
    was, was_pack = looks(hub, inside), digest(pack)
    real_config = Path(os.environ.get("CCX_CONFIG") or Path.home() / ".ccx" / "config.toml").expanduser()
    was_config = digest(real_config) if real_config.is_file() else None

    base.mkdir(parents=True)
    (base / MINE).write_text("ccx restore trial\n", encoding="utf-8")
    new, home, tmp = base / "hub", base / "home", base / "tmp"
    for d in (new, home, tmp, home / "AppData" / "Roaming", home / "AppData" / "Local"):
        d.mkdir(parents=True, exist_ok=True)
    copy = base / pack.name
    shutil.copyfile(pack, copy)
    # 只留系统要的几个变量；家目录、临时文件夹、ccx 的数据和设置全指到试用文件夹；PATH 里没有任何 AI 的命令行
    windows = os.environ.get("SYSTEMROOT", "")
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP}
    env |= {"CCX_HUB": str(new), "CCX_CONFIG": str(base / "user.toml"), "HOME": str(home), "USERPROFILE": str(home),
            "APPDATA": str(home / "AppData" / "Roaming"), "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local"), "XDG_CACHE_HOME": str(home / ".cache"),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"), "CODEX_HOME": str(home / ".codex"), "CODEX_SQLITE_HOME": str(home / ".codex"),
            "TEMP": str(tmp), "TMP": str(tmp), "TMPDIR": str(tmp), "PATH": os.path.join(windows, "System32") if windows else "/usr/bin:/bin",
            "CCX_NO_LOCATE": "1", "CCX_NO_SELF_CHECK": "1", "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_NET_LOOK": "1",
            "CCX_NO_AUTO_ARCHIVE": "1", "CCX_NO_ALARM": "1", "CCX_AB_RATE": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}

    def ccx(*args):
        return subprocess.run([sys.executable, str(code / "ccx.py"), *args], cwd=base, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=600)

    # 就算本机别处装着 AI 的命令行，也当没有；真要上网也连不出去
    env |= {n: "http://127.0.0.1:9" for n in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}
    said = subprocess.run([sys.executable, "-c", "from ccx import config; print(config.paths().hub.resolve()); print(*config.DELEGATE_AGENTS)"],
                          cwd=code, env=env, capture_output=True, text=True, encoding="utf-8").stdout.splitlines()
    where = said[0] if said else "读不出来"
    env |= {f"CCX_{a.upper()}_BIN": "none" for a in (said[1].split() if len(said) > 1 else ())}
    if where != str(new.resolve()):
        stop(f"ccx 没有指到试用文件夹，而是 {where}，什么都没还原")
    print("这次写到：", where)

    began = time.time()
    done = ccx("setup", "--restore", str(copy), "--yes")
    (base / "还原时的输出.txt").write_text(done.stdout, encoding="utf-8")
    says(done.returncode == 0, f"还原命令走完（{time.time() - began:.1f} 秒，全部输出在 {base / '还原时的输出.txt'}）")
    if done.returncode:
        print("  最后几行：", *done.stdout.strip().splitlines()[-5:], sep="\n  ")

    if not done.returncode:
        # 逐个文件和包里比。这几个还原时本来就会改：设置只许变严，账本会合并，所以单独看
        own = {"ccx/settings.toml", "ccx/tiers.toml", "ccx/layout.toml"}
        lost, other, rows = [], [], (0, 0)
        with zipfile.ZipFile(copy) as z:
            for name, entry in inside.items():
                f = new / name
                if not f.is_file():
                    lost.append(name)
                elif name == "ccx/ledger.jsonl":
                    rows = tuple(len({x for x in b.splitlines() if x.strip()}) for b in (z.read(entry), f.read_bytes()))
                elif name not in own and hashlib.sha256(z.read(entry)).hexdigest() != digest(f):
                    other.append(name)
        says(not lost, f"包里的文件都在（{len(inside)} 个）" if not lost else f"少了 {len(lost)} 个：{', '.join(lost[:5])}")
        says(not other, "内容和包里一样" if not other else f"{len(other)} 个和包里不一样：{', '.join(other[:5])}")
        says(rows[1] >= rows[0], f"账本不同的行：包里 {rows[0]}，还原后 {rows[1]}" if "ccx/ledger.jsonl" in inside else
             "包里没有账本（看 ccx doctor 说的原因）")

        # 还原后的那份能不能用：两条只看的命令
        for args in (("config", "list"), ("mem", "search", "ccx"), ("report", "--no-lead")):
            r = ccx(*args)
            says(r.returncode == 0 and "Traceback" not in r.stdout, f"还原后 ccx {' '.join(args)} 能用")
            if r.returncode:
                print("  ", r.stdout.strip()[-300:])

    now = looks(hub, inside)
    changed = sorted(n for n in {*was, *now} if was.get(n) != now.get(n))
    says(digest(pack) == was_pack, "原来的备份包没动")
    says((digest(real_config) if real_config.is_file() else None) == was_config, "真的 ccx 用户设置没动")
    says(not changed, "真的数据文件夹没动" if not changed else f"真的数据文件夹有 {len(changed)} 处变了：{', '.join(changed[:8])}")
    if changed:
        print("  这个小程序不往那里写。先看是不是同时有别的 ccx 或 AI 会话在跑（账本、runs、开工提示会变）；关掉它们再跑一遍")
    left = done.stdout.partition("Left for you:")[2].strip().splitlines()
    print(f"还原后留给人做的 {len(left)} 条，在上面那个输出文件里（里面可能有技能名和设置，别整份贴出去）")
    print("\n结论：" + ("都过了" if not bad else f"有 {len(bad)} 处没过"))
    sys.exit(bool(bad))


def clean(base):
    base = Path(base).resolve()
    if not (base / MINE).is_file() or (base / MINE).read_text(encoding="utf-8") != "ccx restore trial\n":
        stop(f"{base} 不是这个小程序建的，没删")
    shutil.rmtree(base)
    print("删掉了：", base)


if len(sys.argv) in (4, 5) and sys.argv[1] == "try":
    go(*sys.argv[2:4], sys.argv[4] if len(sys.argv) == 5 else None)
elif len(sys.argv) == 3 and sys.argv[1] == "clean":
    clean(sys.argv[2])
else:
    sys.exit(__doc__)
