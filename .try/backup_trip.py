"""make DIR NAME: a hub with data, one upgrade pack of it, by the command line. back DIR NAME: put that pack into a hub just created."""
import json, os, subprocess, sys, time
from pathlib import Path
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
what, at, name = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
hub = Path(os.environ["RUNNER_TEMP"]) / f"hub {what} {name}"
env = {**os.environ, "CCX_HUB": str(hub), "HOME": str(hub.parent / "home"), "USERPROFILE": str(hub.parent / "home")}
os.environ.update(env)
Path(env["HOME"]).mkdir(exist_ok=True)
def ccx(*a, ok=True):
    t = time.time()
    r = subprocess.run([sys.executable, str(root / "ccx.py"), *a], env=env, capture_output=True, text=True, encoding="utf-8", cwd=root)
    print("$ ccx", *a, f"-> {r.returncode} in {time.time() - t:.2f}s\n", r.stdout, r.stderr, flush=True)
    assert (r.returncode == 0) == ok, r.returncode
    return r
ccx("init")
print("hub", hub, hub.exists())
assert (hub / "ccx").is_dir()
if what == "make":
    ccx("mem", "add", f"note of {name} 笔记")
    ccx("config", "set", "defaults.tradeoff", "fast")
    (hub / "skills" / "mine").mkdir(parents=True, exist_ok=True)
    (hub / "skills" / "mine" / "SKILL.md").write_text(f"skill of {name}\n", encoding="utf-8")
    from ccx import ledger
    from ccx.config import paths
    for n in range(300):
        ledger.append_event(paths(), {"type": "test", "note": f"{name} {n}"})
    seen = hub / "ccx" / "backup.json"
    state = json.loads(seen.read_text(encoding="utf-8")) if seen.exists() else {}
    seen.write_text(json.dumps({**state, "seen": ["0.0.1"]}), encoding="utf-8")          # as if another version ran before
    ccx("config", "get", "defaults.tradeoff")
    packs = [Path(json.loads(seen.read_text(encoding="utf-8"))["pack"])]
    print(packs)
    at.mkdir(parents=True, exist_ok=True)
    (at / f"{name}.zip").write_bytes(packs[-1].read_bytes())
else:
    for pack in sorted(at.rglob("*.zip")):
        whose = pack.stem
        out = ccx("setup", "--restore", str(pack), "--yes").stdout
        assert (hub / "skills/mine/SKILL.md").read_text(encoding="utf-8") == f"skill of {whose}\n"
        assert f"note of {whose} 笔记" in ccx("mem", "search", "note").stdout + (hub / "memory/journal.jsonl").read_text(encoding="utf-8")
        assert "fast" in ccx("config", "get", "defaults.tradeoff").stdout
        from ccx import ledger
        from ccx.config import paths
        n = sum(str(r.get("note")).startswith(whose + " ") for r in ledger.rows(paths()))
        print(f"OK {whose} -> {name}: {n} rows")
        assert n == 300
    left = [p.name for p in (hub / "ccx/backups").iterdir() if "incoming" in p.name or "under-way" in p.name]
    assert not left, left
    print("ALL OK", name)
