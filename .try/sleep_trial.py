"""真机小试：额度恢复时把电脑叫醒、重启登录后自己接上。用假的 Claude，不花额度。
只碰一个试用文件夹，不改你的 ccx、环境变量和电源设置。用法见同一处的步骤说明。

  python sleep_trial.py ready  <ccx 代码文件夹> <试用文件夹>   放一份试用的 ccx，看电脑让不让定时叫醒
  python sleep_trial.py sleep  <试用文件夹> [分钟，默认 5]     停在「额度用完」，几分钟后恢复；随后让电脑睡
  python sleep_trial.py boot   <试用文件夹>                    开一件慢活，留着窗口去重启
  python sleep_trial.py look   <试用文件夹>                    醒来或重启登录后看结果
  python sleep_trial.py off    <试用文件夹>                    一条命令全关掉，并核对什么都没留下
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

what, base = sys.argv[1], Path(sys.argv[3 if sys.argv[1] == "ready" else 2]).resolve()
code, hub, work = base / "ccx-code", base / "hub", base / "work"
when = lambda t: time.strftime("%m-%d %H:%M:%S", time.localtime(t))  # noqa: E731


def ps(text):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", text], capture_output=True, text=True, errors="replace")
    return (r.stdout or r.stderr).strip()


def ccx(*args, **env):
    return subprocess.run([sys.executable, str(code / "ccx.py"), *args], cwd=work, env={**os.environ, "CCX_HUB": str(hub), **env},
                          capture_output=True, text=True, encoding="utf-8")


def runs():
    got = [json.loads(f.read_text(encoding="utf-8")) for f in (hub / "ccx" / "runs").glob("*/run.json")] \
        or [json.loads(f.read_text(encoding="utf-8")) for f in hub.glob("**/runs/*/run.json")]
    return sorted(got, key=lambda r: r["ts"])


def entries():
    sys.path.insert(0, str(code))
    from ccx import alarm
    return {n: alarm.there(hub, n == "-wake") for n in ("", "-wake")}


def give(wait=True, **env):
    args = ["run", "--from", "codex", "--to", "claude", "--mode", "write", "--no-fallback", "--review", "off", "add b.py"]
    if wait:
        return json.loads(ccx(*args, **env).stdout)
    return subprocess.call([sys.executable, str(code / "ccx.py"), *args], cwd=work, env={**os.environ, "CCX_HUB": str(hub), **env})


if what == "ready":
    base.mkdir(parents=True)                                    # 已经有就停：不覆盖任何东西
    shutil.copytree(sys.argv[2], code, ignore=shutil.ignore_patterns(".git", ".ccx", "__pycache__", "node_modules"))
    hub.mkdir()
    work.mkdir()
    fake = code / "tests" / "fakes"
    env = {"CCX_HUB": str(hub), "CLAUDE_CONFIG_DIR": str(base / "claude"), "CODEX_HOME": str(base / "codex"),
           "CODEX_SQLITE_HOME": str(base / "codex"), "CCX_CONFIG": str(base / "user.toml"), "CCX_AB_RATE": "0",
           "CCX_CLAUDE_BIN": str(fake / "fake_claude.py"), "CCX_CODEX_BIN": str(fake / "fake_codex.py"),
           "FAKE_LOG": str(base / "calls.jsonl"), "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_QUOTA_PROBE": "1", "PYTHONUTF8": "1"}
    for d in ("claude", "codex"):
        (base / d).mkdir()
    init = code / "ccx" / "__init__.py"                         # 只改这份副本：定时启动它时也只会找到假 AI
    init.write_text(f"import os as _os\n_os.environ.update({env!r})\n" + init.read_text(encoding="utf-8"), encoding="utf-8", newline="")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    (work / "a.py").write_text("x = 1\n", encoding="utf-8")
    for a in (["init", "-q"], ["add", "a.py"], ["commit", "-qm", "init"]):
        subprocess.run([*git, *a], cwd=work, check=True)
    print(ccx("config", "set", "run.go_on", "true").stdout.strip())
    print("电脑支持的睡眠方式：\n" + ps("powercfg /a"))
    print("允许唤醒定时器（0 不许，1 允许，2 只许重要的；AC 是插电时）：\n" + ps("powercfg /q SCHEME_CURRENT SUB_SLEEP bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d | Select-String '0x'"))
elif what == "sleep":
    minutes = float(sys.argv[3]) if len(sys.argv) > 3 else 5
    got = give(FAKE_STATUS_CLAUDE="quota", FAKE_RESETS=str(int(time.time() + minutes * 60 - 120)))
    print("回执：", got.get("go_on"), "\n两条定时在不在：", entries())
    print(f"现在让电脑睡（开始菜单里点睡眠）。它该在 {when(time.time() + minutes * 60)} 前后自己醒，别碰它，再过三分钟来看。")
elif what == "boot":
    print("这件活会一直跑。看到这行后等一分钟，不关窗口，直接从开始菜单重启；登录后等两分钟再看。", flush=True)
    give(wait=False, FAKE_STATUS_CLAUDE="trickle", FAKE_HANG_S="1800")
elif what == "look":
    for r in runs():
        on = r.get("went_on") or {}
        print(r["run_id"], "开工", when(r["ts"]), "结果", r.get("kind") or r.get("state"), "做成" if r.get("ok") else "没做成",
              f"｜自己接上 {when(on['at'])}（{on['why']}，第 {on['n']} 次）" if on else "", r.get("go_on") or "")
    print("定时还在不在（都该是 False）：", entries())
    err = [f.read_text(encoding="utf-8") for f in hub.glob("**/go-on-error.txt")]
    print("出错记录：", err or "没有")
    print("最近是什么叫醒了电脑：\n" + ps("powercfg /lastwake"))
    print("最近几次睡和醒（42 睡，107 醒，1 醒来的原因，506/507 现代待机的进出）：\n" + ps(
        "Get-WinEvent -FilterHashtable @{LogName='System';StartTime=(Get-Date).AddHours(-3);ProviderName='Microsoft-Windows-Kernel-Power',"
        "'Microsoft-Windows-Power-Troubleshooter'} -MaxEvents 20 -ErrorAction SilentlyContinue | Where-Object {$_.Id -in 1,42,107,506,507} | "
        "ForEach-Object { $_.TimeCreated.ToString('MM-dd HH:mm:ss') + ' ' + $_.Id + ' ' + ($_.Message -replace '\\s+',' ') }"))
elif what == "off":
    print(ccx("config", "set", "run.go_on", "false").stdout.strip())
    left = entries()
    print("定时还在不在：", left, "，什么都没留下" if not any(left.values()) else "，还有留下的，把这行发回来")
    sys.exit(any(left.values()))
else:
    sys.exit(__doc__)
