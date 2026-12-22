"""`mcp_handoff.py practice`: the MCP job tools with pretend AIs, in a folder of their own (docs/mcp-jobs.md).
Everything is the real ccx except the two AI programs (practice_ai.py): no login, no network, no cost."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from . import config
from .handoff_store import Rejected, init, validate_id

MARK = "ccx-practice.txt"
ROOM = "practice"
# what could lead to a real AI, its login or this machine's own ccx
OWN = re.compile(r"(CCX|CLAUDE|CODEX|ANTHROPIC|OPENAI|GEMINI|GOOGLE|DSH|ANTIGRAVITY)|.*_(API_KEY|TOKEN|BASE_URL)$", re.I)


def enter(folder: Path, actor: str, ask: bool = False, agree: bool = False) -> tuple[Path, dict]:
    """Make the folder, or take up an earlier one, and point this process at it. (state, checks) for the server."""
    folder = folder.resolve()
    validate_id(actor)
    if folder.exists() and any(folder.iterdir()) and not (folder / MARK).is_file():
        raise Rejected(f"{folder} holds other files; practice needs a new or empty folder")
    project, state = folder / "project", folder / "state"
    for d in ("hub", "codex", "claude", "dsh", "project"):
        (folder / d).mkdir(parents=True, exist_ok=True)
    (folder / MARK).write_text("Made by ccx for practice with pretend AIs. Delete the folder when you are done.\n", encoding="utf-8")
    for name in [n for n in os.environ if OWN.match(n)]:
        del os.environ[name]
    pretend = str(Path(__file__).with_name("practice_ai.py"))
    os.environ.update({f"CCX_{a.upper()}_BIN": pretend if a in ("codex", "claude") else str(folder / "not-installed")
                       for a in config.DELEGATE_AGENTS})
    os.environ.update({
        "CCX_HUB": str(folder / "hub"), "CCX_CONFIG": str(folder / "config.toml"), "CODEX_HOME": str(folder / "codex"),
        "CODEX_SQLITE_HOME": str(folder / "codex"), "CLAUDE_CONFIG_DIR": str(folder / "claude"), "DSH_HOME": str(folder / "dsh"),
        "CCX_AB_RATE": "0", "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_LOCATE": "1", "CCX_NO_AUTO_ARCHIVE": "1",
        "CCX_PRACTICE": "run the command of this practice server once more with --agree at its end"})
    if not (project / ".git").exists():
        (project / "README.md").write_text("A project to practise on.\n", encoding="utf-8")
        for name, code in (("passes", "print('ok')"), ("fails", "raise SystemExit('practice: this check always fails')")):
            (project / f"{name}.py").write_text(code + "\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=practice", "-c", "user.email=practice@example.invalid",
                                                    "commit", "-qm", "start"]):
            _run("git", *args, cwd=project)
    if not state.exists():
        init(state, ROOM, project, sorted({actor, "claude", "codex"}))
    if ask and not (config.Paths(folder / "hub").state / "projects.json").exists():
        _run(*config.ccx_argv(), "projects", "scan", "--root", str(folder), cwd=project)      # listed, so its level is asked for
    if agree:
        _run(*config.ccx_argv(), "autonomy", "set", "L2", "--project", project.name, cwd=project)
    return state, {name: f'"{sys.executable}" {name}.py' for name in ("passes", "fails")}


def _run(*argv: str, cwd: Path) -> None:
    r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
                       stdin=subprocess.DEVNULL)
    if r.returncode:
        raise Rejected(f"practice: {argv[0]} ended with {r.returncode}: {(r.stderr or r.stdout).strip()[-300:]}")
