"""Where does the whole session-start hook (`ccx mem delta --as claude`) spend its time? (#1288)

Builds a fake hub and a fake project in a temporary folder (never a real hub; HOME is a temporary folder too),
then runs the real command in a fresh Python process, with the hook time limit switched off, and prints
(a) wall time from process start to exit and (b) the inclusive time of each step, as the median of several runs.
Detached helper processes (archive, project scan, benchmark refresh, the start summary of #1689) are not started;
they are only counted. Without the start summary the hook does its counts and upkeep itself: the most it can take.

    python scripts/bench_hook_start.py --repo . [--runs 30,300,3000] [--repeat 7] [--case base|projects|tasks|all]
                                       [--bytecode] [--busy K]

--bytecode: let Python read and write .pyc files for the "as the hook runs it" column (default: not, as on a machine
that sets PYTHONDONTWRITEBYTECODE). --busy K: keep K busy-loop processes (started here, ended here by their PID)
running meanwhile, to see the hook on a busy machine. Times are warm-cache medians over fresh processes.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STEPS = [  # (module, attribute) wrapped for timing; inclusive time per call, summed
    ("ccx.cli", "main"),
    ("ccx.memory", "delta"), ("ccx.memory", "stale"), ("ccx.memsuggest", "ranked"),
    ("ccx.project", "pending_handoff"), ("ccx.project", "delta_text"),
    ("ccx.takeover", "start_line"), ("ccx.takeover", "commit"), ("ccx.relay_hint", "pending_line"),
    ("ccx.commands.memory", "_unfinished_tasks"), ("ccx.queue", "unfinished_line"),
    ("ccx.needsyou", "waiting"), ("ccx.projects", "load"),
    ("ccx.startup_maintenance", "maintain"), ("ccx.verdicts", "soft_verdicts"), ("ccx.ability", "refresh"),
    ("ccx.ability", "_stat"), ("ccx.ability", "_observation"),
    ("ccx.archive_worker", "schedule"), ("ccx.projects", "refresh_later"), ("ccx.learn", "refresh_benchmarks_later"),
    ("ccx.config", "load_config"), ("ccx.ledger", "_read_rows"), ("ccx.ledger", "load_run"),
]

CHILD = r'''
import importlib, json, os, subprocess, sys, time
t_start = time.perf_counter()
sys.path.insert(0, sys.argv[1])
steps = json.loads(sys.argv[2])
os.environ["CCX_HOOK_TIMEOUT_S"] = "0"
stats = {}
import importlib.abc, importlib.machinery
by_mod = {}
for mod, name in steps:
    by_mod.setdefault(mod, []).append(name)
def wrap_in(m, mod):
    for name in by_mod.get(mod, ()):
        f = getattr(m, name, None)
        if f is None:
            stats.setdefault("MISSING " + mod + "." + name, [0, 0.0]); continue
        key = mod.replace("ccx.", "") + "." + name
        def mk(f, key):
            def w(*a, **k):
                t = time.perf_counter()
                try:
                    return f(*a, **k)
                finally:
                    s = stats.setdefault(key, [0, 0.0]); s[0] += 1; s[1] += (time.perf_counter() - t) * 1000
            return w
        setattr(m, name, mk(f, key))
class Loader(importlib.abc.Loader):
    def __init__(self, inner, mod): self.inner, self.mod = inner, mod
    def create_module(self, spec): return self.inner.create_module(spec)
    def exec_module(self, module):
        t = time.perf_counter()
        self.inner.exec_module(module)
        imports[self.mod] = imports.get(self.mod, 0) + (time.perf_counter() - t) * 1000   # includes what it imports
        wrap_in(module, self.mod)
imports = {}
class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name not in by_mod and not name.startswith("ccx"):
            return None
        for f in sys.meta_path:
            if f is self: continue
            spec = f.find_spec(name, path, target) if hasattr(f, "find_spec") else None
            if spec is not None:
                if name in by_mod and spec.loader is not None:
                    spec.loader = Loader(spec.loader, name)
                return spec
        return None
sys.meta_path.insert(0, Finder())
t = time.perf_counter()
import ccx.cli
t_import = (time.perf_counter() - t) * 1000
spawn = {"git_or_other": 0, "git_ms": 0.0, "detached": 0}
real_popen = subprocess.Popen
class Fake:
    def __init__(self, *a, **k): self.pid = 0
    def wait(self, *a, **k): return 0
def popen(*a, **k):
    if k.get("stdout") == subprocess.DEVNULL and k.get("stdin") == subprocess.DEVNULL:
        spawn["detached"] += 1
        return Fake()
    t = time.perf_counter()
    spawn["git_or_other"] += 1
    try:
        return real_popen(*a, **k)
    finally:
        spawn["git_ms"] += (time.perf_counter() - t) * 1000
subprocess.Popen = popen
out_dev = open(os.devnull, "w")
real_out = sys.stdout
sys.stdout = out_dev
t = time.perf_counter()
rc = ccx.cli.main(["mem", "delta", "--as", "claude"])
t_main = (time.perf_counter() - t) * 1000
sys.stdout = real_out
print(json.dumps({"rc": rc, "import_ms": t_import, "main_ms": t_main, "py_total_ms": (time.perf_counter() - t_start) * 1000,
                  "stats": stats, "spawn": spawn, "imports": {k: round(v, 1) for k, v in imports.items()}}))
'''


BYTECODE = False


def git(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def gen(root: Path, n: int, case: str) -> tuple[Path, Path, Path]:
    hub, home = root / "hub", root / "home"
    runs = hub / "ccx" / "runs"
    runs.mkdir(parents=True)
    home.mkdir()
    proj = root / "work" / "main"
    proj.mkdir(parents=True)
    git("init", "-q", cwd=proj)
    nproj = 300 if case in ("projects", "all") else 20
    cwds = [proj] + []
    for i in range(nproj):
        d = root / "work" / f"p{i}"
        (d / ".git").mkdir(parents=True)
        cwds.append(d)
    now = time.time()
    rows = []
    for i in range(n):
        rid = f"2026{(i % 12) + 1:02d}{(i % 28) + 1:02d}-{i:06d}-ab12"
        age = (i / max(n, 1)) * 30 * 86400                     # spread over the last 30 days
        ts = now - age - 7200
        cwd = str(cwds[i % len(cwds)])
        judged = i % 3 == 0
        rec = {"run_id": rid, "label": None, "to": "codex", "caller": "claude", "mode": "write", "cwd": cwd,
               "tier": "T1", "state": "finished", "ok": True, "kind": "ok", "ts": ts, "session_id": None,
               "first_rung": "codex:gpt-6-luna:low",
               "attempts": [{"agent": "codex", "rung": "codex:gpt-6-luna:low", "model": "gpt-6-luna", "effort": "low",
                             "seconds": 12.0, "usage": {"input_tokens": 1000, "output_tokens": 200}, "ae_usd": 0.002,
                             "events": ["x" * 60] * 8} for _ in range(2)],
               "result": {"status": "done", "summary": "did it " * 120, "files_changed": [f"src/f{j}.py" for j in range(12)],
                          "verification": "ran tests " * 40},
               "check": {"cmd": "python -m pytest -q", "exit": 0, "tail": "." * 400}, "route": {"why": "r" * 300}}
        if judged:
            rec["verdict"] = {"ok": True, "soft": False}
        d = runs / rid
        d.mkdir()
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        (d / "brief.md").write_text("## Task\nAdd a parser\n## Finish\n", encoding="utf-8")
        os.utime(d / "run.json", (ts, ts))
        row = {k: rec[k] for k in ("run_id", "label", "to", "caller", "mode", "cwd", "tier", "ok", "ts", "kind")}
        row.update(status="done", rungs=["codex:gpt-6-luna:low"], usage={"input_tokens": 2000, "output_tokens": 400})
        rows.append(row)
        if judged:
            rows.append({"type": "verify", "run_id": rid, "ok": True, "ts": ts + 60})
    (hub / "ccx" / "ledger.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    if case in ("projects", "all"):                              # the catalog of many project folders
        cat = {"scanned_at": now, "roots": [], "projects": [{"path": str(c), "name": c.name} for c in cwds]}
        (hub / "ccx" / "projects.json").write_text(json.dumps(cat), encoding="utf-8")
    ntask = 300 if case in ("tasks", "all") else 3
    tasks = proj / ".ccx" / "tasks"
    for i in range(ntask):
        tid = f"20261201-{i:04d}-task{i}"
        d = tasks / tid
        d.mkdir(parents=True)
        steps = [{"n": k + 1, "title": f"step {k}", "status": "done" if k < 2 else "todo"} for k in range(5)]
        plan = {"id": tid, "title": f"task {i}", "created": "2026-12-01T00:00:00Z", "agent": "claude", "steps": steps}
        if i % 4 == 0 and case not in ("tasks", "all"):
            plan["finished"] = True
        (d / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
        (d / "progress.jsonl").write_text("".join(json.dumps({"ts": "2026-12-01T00:00:00Z", "event": "note"}) + "\n" for _ in range(20)), encoding="utf-8")
        (d / "checkpoint.md").write_text("# brief\n" * 30, encoding="utf-8")
    return hub, home, proj


def child(repo: Path, hub: Path, home: Path, proj: Path) -> dict:
    env = {**os.environ, "CCX_HUB": str(hub), "HOME": str(home), "USERPROFILE": str(home), "CCX_NO_START_ARCHIVE": "1",
           "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_SELF_CHECK": "1", "CCX_NO_START_SUMMARY": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    for k in ("CCX_ROLE", "CCX_HOOK_TIMEOUT_S", "CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME"):
        env.pop(k, None)
    t = time.perf_counter()
    r = subprocess.run([sys.executable, "-c", CHILD, str(repo), json.dumps(STEPS)], cwd=proj, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    wall = (time.perf_counter() - t) * 1000
    if r.returncode:
        raise SystemExit(r.stderr[-2000:])
    out = json.loads(r.stdout.strip().splitlines()[-1])
    out["wall_ms"] = wall
    return out


def plain(repo: Path, hub: Path, home: Path, proj: Path) -> float:
    """The command as the hook runs it (`python ccx.py mem delta --as claude`), nothing instrumented: wall ms."""
    env = {**os.environ, "CCX_HUB": str(hub), "HOME": str(home), "USERPROFILE": str(home), "CCX_NO_START_ARCHIVE": "1",
           "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_SELF_CHECK": "1", "CCX_NO_START_SUMMARY": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    for k in ("CCX_ROLE", "CCX_HOOK_TIMEOUT_S", "CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME") + (
            ("PYTHONDONTWRITEBYTECODE",) if BYTECODE else ()):
        env.pop(k, None)
    t = time.perf_counter()
    r = subprocess.run([sys.executable, str(repo / "ccx.py"), "mem", "delta", "--as", "claude"], cwd=proj, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    return (time.perf_counter() - t) * 1000


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--runs", default="30,300,3000")
    ap.add_argument("--repeat", type=int, default=7)
    ap.add_argument("--case", default="base", help="base | projects | tasks | all")
    ap.add_argument("--json", default=None, help="write the medians here")
    ap.add_argument("--bytecode", action="store_true")
    ap.add_argument("--busy", type=int, default=0)
    a = ap.parse_args()
    global BYTECODE
    BYTECODE = a.bytecode
    busy = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(a.busy)]
    try:
        _run(a)
    finally:
        for b in busy:
            b.kill()
        for b in busy:
            b.wait()


def _run(a) -> None:
    repo = Path(a.repo).resolve()
    report = {}
    print(f"python {sys.version.split()[0]}  case={a.case}  repeat={a.repeat}  (median of fresh processes, warm OS cache)")
    for n in map(int, a.runs.split(",")):
        root = Path(tempfile.mkdtemp(prefix="bench-memdelta-"))
        try:
            hub, home, proj = gen(root, n, a.case)
            first = child(repo, hub, home, proj)                        # the first time: caches are empty
            plains = [plain(repo, hub, home, proj) for _ in range(a.repeat)]
            rows = [child(repo, hub, home, proj) for _ in range(a.repeat)]
            med = lambda f: statistics.median(f(r) for r in rows)
            keys = sorted({k for r in rows for k in r["stats"]})
            res = {"plain": statistics.median(plains), "wall": med(lambda r: r["wall_ms"]), "import": med(lambda r: r["import_ms"]),
                   "main": med(lambda r: r["main_ms"]), "first_wall": first["wall_ms"], "first_main": first["main_ms"],
                   "steps": {k: [rows[0]["stats"][k][0], statistics.median(r["stats"].get(k, [0, 0.0])[1] for r in rows)]
                             for k in keys},
                   "imports": {k: statistics.median(r["imports"].get(k, 0) for r in rows) for k in sorted({k for r in rows for k in r["imports"]})},
                   "git_spawns": rows[0]["spawn"]["git_or_other"], "git_ms": med(lambda r: r["spawn"]["git_ms"]),
                   "detached": rows[0]["spawn"]["detached"]}
            report[n] = res
            print(f"\n== {n} runs in the ledger ==  as the hook runs it (no instrumentation): {res['plain']:.0f} ms;  instrumented whole process {res['wall']:.0f} ms  (python+imports before main "
                  f"{res['wall'] - res['main']:.0f}, main {res['main']:.0f});  the very first time: {res['first_wall']:.0f} ms")
            print(f"   child processes: {res['git_spawns']} ({res['git_ms']:.0f} ms to start them), detached helpers skipped: {res['detached']}")
            print("   import cost inside main (each includes what it pulls in): " + ", ".join(
                f"{k.replace('ccx.', '')} {v:.0f}" for k, v in sorted(res["imports"].items(), key=lambda kv: -kv[1]) if k != "ccx.cli" and v >= 5))
            for k, (calls, ms) in sorted(res["steps"].items(), key=lambda kv: -kv[1][1]):
                print(f"   {k:38s} {ms:8.1f} ms  x{calls}")
        finally:
            shutil.rmtree(root, ignore_errors=True)
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
