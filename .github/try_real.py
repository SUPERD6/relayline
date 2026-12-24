"""Not for main: the real Claude Code and Codex against the pretend service, no login, no quota."""
import json, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, os.getcwd())
os.environ["CCX_HUB"] = tempfile.mkdtemp()
from ccx import agents, config, selfcheck
p = config.paths()
p.state.mkdir(parents=True, exist_ok=True)
cfg = config.load_config(p)
for a in ("claude", "codex"):
    tool = agents.stand_in(a)
    print("==", a, agents.find_bin(a), "cannot:", tool.cannot(), "runs commands:", tool.runs_commands(), flush=True)
    if not tool.cannot():
        for mode in ("write", "read"):
            t = time.time()
            print(mode, json.dumps(selfcheck._run(p, cfg, a, tool, mode))[:1800], round(time.time() - t, 1), "s", flush=True)
t = time.time()
for a, row in selfcheck.look(p, cfg, "all").items():
    print(a, selfcheck.line(row), flush=True)
print(round(time.time() - t, 1), "s; left behind:", list((p.state / "cli-check").glob("*")))
