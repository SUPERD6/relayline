"""Runs another fake after doing what a plan says, for work that changes hands and reviews that come later.

`fake_shift.py <agent> <plan folder> <fake>` stands for the agent's program. <plan folder>/<agent>.<n>.json is one
step for each call that does work: {"files": {name: text}, "quota": true, "status": "blocked", "hang": true}, and "git":
[arguments, ...] for git commands after the files. It writes the files and, with "quota", ends as the
fake does when its limit is reached. No step left: it does nothing more than the fake. A call that reviews is written to
<plan folder>/reviews.jsonl (who, the prompt, the files it finds) and answers with the next word of <agent>.says
("pass", "issues", "quota", "api_error", or "hang": no answer for a minute; one per line; "pass" when none is left)."""
import io
import json
import os
import runpy
import subprocess
import sys
import time
from pathlib import Path

agent, plan, fake = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
argv = sys.argv[4:]
works = "exec" in argv or "-p" in argv or "--print" in argv
prompt = ""
if works and not {"--version", "login"} & set(argv):
    raw = sys.stdin.buffer.read()
    sys.stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
    prompt = raw.decode("utf-8", "replace")
    files = {f.name: f.read_text(encoding="utf-8") for f in Path.cwd().glob("*.py")}
    if "[ccx review" in prompt:
        with open(plan / "reviews.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"who": agent, "prompt": prompt, "files": files, "cwd": str(Path.cwd())}) + "\n")
        said = plan / f"{agent}.says"
        words = said.read_text(encoding="utf-8").split() if said.exists() else []
        word = words[0] if words else "pass"
        said.write_text("\n".join(words[1:]), encoding="utf-8")
        if word == "hang":
            time.sleep(60)
        if word in ("quota", "api_error"):
            os.environ[f"FAKE_STATUS_{agent.upper()}"] = word
        else:
            os.environ[f"FAKE_STATUS_{agent.upper()}"] = "done"
            os.environ["FAKE_REVIEW"], os.environ["FAKE_SUMMARY"] = word, f"REVIEW: {word}"
    else:
        step = {}
        for todo in sorted(plan.glob(f"{agent}.*.json")):
            try:                                         # two calls at once never take the same one. Not by renaming it:
                todo.with_suffix(".taken").open("x").close()      # on Windows both renames can succeed, the later one wins
            except FileExistsError:
                continue
            step = json.loads(todo.read_text(encoding="utf-8"))
            todo.unlink()
            break
        for name, text in (step.get("files") or {}).items():
            Path(name).write_text(text, encoding="utf-8") if text is not None else Path(name).unlink()
        for args in step.get("git") or []:
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], check=True, stdout=subprocess.DEVNULL)
        if step.get("hang"):
            time.sleep(60)
        os.environ[f"FAKE_STATUS_{agent.upper()}"] = "quota" if step.get("quota") else step.get("status", "done")
sys.path.insert(0, str(Path(fake).parent))
sys.argv = [fake, *argv]
runpy.run_path(fake, run_name="__main__")
