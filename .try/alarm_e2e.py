"""Windows' own Task Scheduler and a fake Claude Code: a limit stops a run, the alarm goes on with it, nothing stays behind."""
import json, os, subprocess, sys, time
from pathlib import Path
repo = Path(__file__).resolve().parents[1]
base = Path("C:/ccx try/a & b"); hub, work = base / "hub", base / "work"
for d in (hub, work, base / "claude", base / "codex"):
    d.mkdir(parents=True)
env = {"CCX_HUB": str(hub), "CLAUDE_CONFIG_DIR": str(base / "claude"), "CODEX_HOME": str(base / "codex"),
       "CODEX_SQLITE_HOME": str(base / "codex"), "CCX_CONFIG": str(base / "user.toml"), "CCX_AB_RATE": "0",
       "CCX_CLAUDE_BIN": str(repo / "tests/fakes/fake_claude.py"), "CCX_CODEX_BIN": str(repo / "tests/fakes/fake_codex.py"),
       "FAKE_LOG": str(base / "calls.jsonl"), "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_NET_LOOK": "1",
       "PYTHONUTF8": "1"}
import winreg
with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:      # what the entry's start gets
    for n, v in env.items():
        winreg.SetValueEx(k, n, 0, winreg.REG_SZ, v)
os.environ.update(env)
sys.path.insert(0, str(repo))
from ccx import alarm, standby
from ccx.config import paths
p = paths()
def ccx(*a, **e):
    r = subprocess.run([sys.executable, str(repo / "ccx.py"), *a], cwd=work, env={**os.environ, **e}, capture_output=True, text=True, encoding="utf-8")
    print("$ ccx", *a[:6], "->", r.returncode, r.stderr[-300:]); return r.stdout
def query():
    r = subprocess.run(["schtasks", "/Query", "/TN", alarm.name(hub, True), "/V", "/FO", "LIST"], capture_output=True, text=True, errors="replace")
    return r.stdout or r.stderr
def none():
    return alarm.there(hub) is alarm.there(hub, True) is False
g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
(work / "a.py").write_text("x = 1\n")
for a in (["init", "-q"], ["add", "a.py"], ["commit", "-qm", "i"]):
    subprocess.run([*g, *a], cwd=work, check=True)
print(ccx("config", "set", "run.go_on", "true"), ccx("config", "set", "run.keep_awake", "true"))
print("user", "\\" in alarm._user(), "shut down", standby._last_shutdown(), "plugged in", standby.awake.on_mains())
fails = []
def check(what, ok):
    print("OK  " if ok else "FAIL", what, flush=True); ok or fails.append(what)
def run(resets, *more):
    out = ccx("run", "--from", "codex", "--to", "claude", "--mode", "write", "--no-fallback", "--review", "off", *more, "add b.py",
              FAKE_STATUS_CLAUDE="quota", FAKE_RESETS=str(int(resets)))
    return json.loads(out)
def runs():
    return sorted((json.loads(f.read_text(encoding="utf-8")) for f in p.runs.glob("*/run.json")), key=lambda r: r["ts"])
got = run(time.time() - 120)          # back "now": the soonest is a minute from now
print(got.get("go_on")); print(query())
check("registered", alarm.there(hub) is alarm.there(hub, True) is True)
t0 = time.time()
while time.time() - t0 < 240 and (len(runs()) < 2 or runs()[-1]["state"] == "running" or none() is False):
    time.sleep(1)
rs = runs(); print("after", round(time.time() - t0), "s", [(r["run_id"], r["kind"], r.get("went_on"), r.get("go_on")) for r in rs])
check("went on by itself", len(rs) == 2 and rs[-1].get("went_on", {}).get("why") == "quota" and rs[-1]["ok"])
check("nothing left in Windows", none())
check("nothing left in the hub", not (p.state / "go-on.json").exists())
for f in ("go-on-error.txt",):
    if (p.state / f).exists(): print((p.state / f).read_text(encoding="utf-8")); fails.append(f)
for f in p.runs.glob("*/bg.log"): print("bg.log:", f.read_text(encoding="utf-8", errors="replace")[:1500])
# far ahead: off removes it at once
got = run(time.time() + 7200); print(got.get("go_on"))
q = query(); print(q)
check("registered for later", alarm.there(hub) is alarm.there(hub, True) is True)
t = time.time(); print(ccx("config", "set", "run.go_on", "false")); print("off took", round(time.time() - t, 2))
check("off removes it", none())
# a person judges it: gone at once
ccx("config", "set", "run.go_on", "true")
got = run(time.time() + 7200); check("registered again", alarm.there(hub, True) is True)
ccx("verify", got["run_id"], "--ok", "0", "--reason", "wrong"); check("a verdict removes it", none())
# time it costs
ccx("config", "set", "run.go_on", "true")
from ccx.config import load_config
t = time.perf_counter(); alarm.put(hub, ["x"], time.time() + 999, True); a = time.perf_counter(); alarm.put(hub, ["x"], time.time() + 1999, True)
b = time.perf_counter(); alarm.drop(hub); c = time.perf_counter()
print("put", round(a - t, 3), "again", round(b - a, 3), "drop", round(c - b, 3))
# a hub that went away
r = subprocess.run([str(Path(sys.executable).with_name("pythonw.exe")), str(repo / "ccx/commands/go_on.py"), "C:\\not there"]); check("a hub that is gone", r.returncode == 0)
sys.exit(bool(fails))
