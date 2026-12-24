"""A pretend AI for `mcp_handoff.py practice` (docs/mcp-jobs.md): it answers as `codex exec` or `claude -p` would, without
a login, the network or a model. What it does is asked for in the task: `practice: partial`. Not used by anything else."""
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

if __name__ == "__main__":                                 # run as a file: the package's folder, not ccx/ with its queue.py
    HERE = Path(__file__).resolve().parent
    sys.path[:] = [str(HERE.parent), *(p for p in sys.path if os.path.realpath(p) != str(HERE))]
from ccx.agents.codex_log import TURN_DONE, TURN_FAILED  # noqa: E402

WORDS = ("partial", "blocked", "failed", "no-quota", "half", "slow", "issues", "issues-stay")
# `practice: half`: codex writes the first file and has no quota left, whoever goes on writes the second (demo_story.py)
HALVES = (("slug.py", 'import re\n\n\ndef slugify(s):\n    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")\n'),
          ("test_slug.py", 'import unittest\n\nfrom slug import slugify\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n'
                           '        self.assertEqual(slugify("Hello, World!"), "hello-world")\n'))
CORRECTED = "pretend: corrected"           # what the reviewer looks for in the change


def main() -> int:
    argv = sys.argv[1:]
    codex = argv[:1] == ["exec"]
    if not codex and "-p" not in argv:                     # version, login, archive: nothing to do
        print({"--version": "practice 0.0.0", "login": "Logged in using practice", "auth": '{"loggedIn": true}'}.get("".join(argv[:1]), ""))
        return 0
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    prompt = sys.stdin.read()
    review = "[ccx review" in prompt
    resumed = argv[2] if argv[1:2] == ["resume"] else argv[argv.index("--resume") + 1] if "--resume" in argv else ""
    session = resumed or str(uuid.uuid4())
    asked = {word: n for word, n in re.findall(r"practice:\s*([a-z][a-z-]*)(?:\s+(\d{1,4}))?", prompt) if word in WORDS}
    memory = Path(os.environ["CCX_HUB"]) / "practice" / f"{session}.json"        # a session goes on without the task repeated
    if not asked and memory.exists():
        asked = json.loads(memory.read_text(encoding="utf-8"))
    memory.parent.mkdir(exist_ok=True)
    memory.write_text(json.dumps(asked), encoding="utf-8")
    write = not review and ('sandbox_mode="workspace-write"' if codex else "acceptEdits") in argv
    say(codex, session)
    if "slow" in asked and not review:
        for left in range(int(asked["slow"] or 20), 0, -1):
            command(codex, session, f"pretend work, {left} s left")
            time.sleep(1)
    half = HALVES[0 if codex else 1] if write and "half" in asked else None
    if half:
        Path(half[0]).write_text(half[1], encoding="utf-8", newline="")
    if codex and not review and ("no-quota" in asked or half):
        return refuse(codex, session, "usage limit reached, try again at 18:00")
    if not review and "failed" in asked:
        return refuse(codex, session, "pretend: it ended with an error")
    status = "done" if review else next((s for s in ("partial", "blocked") if s in asked), "done")
    files, questions = [], ["pretend: what is missing?"] if status == "blocked" else []
    if half:
        files = [half[0]]
    elif write and status != "blocked":
        name = f"practice-{session[:8]}.txt"
        fixing = Path(name).exists()
        Path(name).write_text(f"{'codex' if codex else 'claude'} (practice)\n{CORRECTED if fixing else 'first try'}\n", encoding="utf-8")
        files = [name]
    summary = f"pretend: {status}"
    if review:
        bad = "issues-stay" in asked or "issues" in asked and CORRECTED not in prompt
        questions = ["[must] practice.txt:1 - a pretend problem"] if bad else []
        summary = "REVIEW: issues" if bad else "REVIEW: pass"
    answer = {"status": status, "summary": summary, "files_changed": files, "commands_run": [], "verification": "not-run",
              "open_questions": questions, "next_step": ""}
    marker = "Return these two fields unchanged in the final JSON result: "
    if marker in prompt:
        answer |= json.loads(prompt.rsplit(marker, 1)[1].splitlines()[0])
    text = json.dumps(answer)
    if codex:
        out({"type": "item.completed", "item": {"id": "a", "type": "agent_message", "text": text}})
        out({"type": TURN_DONE, "usage": {"input_tokens": 1200, "cached_input_tokens": 800, "output_tokens": 150}})
        if "-o" in argv:
            Path(argv[argv.index("-o") + 1]).write_text(text, encoding="utf-8")
    else:
        out({"type": "result", "subtype": "success", "is_error": False, "session_id": session, "result": text,
             "structured_output": answer, "total_cost_usd": 0.01, "usage": {"input_tokens": 10, "output_tokens": 200}})
    return 0


def out(event: dict) -> None:
    print(json.dumps(event))


def say(codex: bool, session: str) -> None:
    out({"type": "thread.started", "thread_id": session} if codex else
        {"type": "system", "subtype": "init", "session_id": session, "model": "practice"})
    if codex:
        out({"type": "turn.started"})


def command(codex: bool, session: str, text: str) -> None:
    out({"type": "item.completed", "item": {"id": text, "type": "command_execution", "command": text, "aggregated_output": "",
                                            "exit_code": 0, "status": "completed"}} if codex else
        {"type": "assistant", "session_id": session, "message": {"id": text, "content": [
            {"type": "tool_use", "id": text, "name": "Bash", "input": {"command": text}}]}})


def refuse(codex: bool, session: str, why: str) -> int:
    if codex:
        out({"type": "error", "message": why})
        out({"type": TURN_FAILED, "error": {"message": why}})
    else:
        out({"type": "result", "subtype": "error", "is_error": True, "session_id": session, "result": why,
             "usage": {"input_tokens": 0, "output_tokens": 0}, "total_cost_usd": 0.0})
    return 1


if __name__ == "__main__":
    sys.exit(main())
