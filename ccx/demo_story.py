"""What `ccx demo` plays before its page: Codex is given a job, runs out of quota half way, Claude Code finishes it and
ccx runs the check. The two AIs are pretend ones (practice_ai.py), everything else is the real ccx: each line is read
from the record of that run. In a folder of its own; no login, network or cost. Needs git."""
from __future__ import annotations

import json
import locale
import os
import re
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__" and not __package__:
    HERE = Path(__file__).resolve().parent                 # the package's folder, not ccx/ with its queue.py
    sys.path[:] = [str(HERE.parent), *(p for p in sys.path if os.path.realpath(p) != str(HERE))]

TASK = "Write slugify() in slug.py, with a test"
CHECK = "python -m unittest -q test_slug"
WORDS = {
    "en": {"title": "One AI runs out of quota in the middle of a job",
           "note": "pretend AIs, the real ccx; no account, no network, nothing of yours is read or changed",
           "picture": "pretend AIs, the real ccx · play it yourself: ccx demo", "you": "you", "job": "let Codex do this: {task}", "wrote": "wrote {files}", "stop": "stops: \"{why}\"",
           "over": "gives the job to {to}, with the task and what is there already",
           "check": "runs the check itself: {cmd}: {result}", "passed": "passed", "failed": "FAILED",
           "end": "Only jobs handed out through ccx move like this; the conversation you have open does not. With two "
                  "vendors, an independent review waits until the first one has quota again."},
    "zh": {"title": "一家 AI 做到一半，额度用完了",
           "note": "两家 AI 是假的，ccx 是真的；不用账号、不联网，不读也不改你的任何东西",
           "picture": "两家 AI 是假的，ccx 是真的 · 自己看：ccx demo", "you": "你", "job": "让 Codex 做：{task}", "wrote": "写了 {files}", "stop": "停了：「{why}」",
           "over": "把活交给 {to}，任务和已经写好的一起带过去",
           "check": "自己跑验收：{cmd}：{result}", "passed": "通过", "failed": "没过",
           "end": "只有经 ccx 派出去的活会这样换；你自己开着的对话不会自己换。只有两家时，要等前一家额度回来，才有另一家来审。"}}


def language() -> str:
    """The language of this terminal: the person's ccx settings are not read for a demo."""
    said = next((v for v in map(os.environ.get, ("LC_ALL", "LC_MESSAGES", "LANG")) if v), "") or locale.getlocale()[0] or ""
    return "zh" if said.lower().startswith(("zh", "chinese")) else "en"


def record(folder: Path) -> tuple[dict, list[str]]:
    """Play it in `folder` (new or empty): the run's record, and the files the second AI was told are there already.
    Changes this process's environment."""
    from ccx import ledger, practice
    from ccx.config import ccx_argv
    lead, first = practice.PLAYED
    practice.enter(folder, "demo")
    project = folder.resolve() / "project"
    r = subprocess.run([*ccx_argv(), "run", "--from", lead, "--to", first, "--mode", "write", "--review", "off", "--check",
                        CHECK.replace("python", f'"{sys.executable}"', 1), f"{TASK}. practice: half"], cwd=project,
                       capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    run = Path(os.environ["CCX_HUB"]) / "ccx" / "runs" / json.loads(r.stdout)["run_id"]
    rec = ledger.read_record(run / "run.json")
    told = (run / rec["quota_fallback"]["prompt"]).read_text(encoding="utf-8")
    return rec, re.findall(r"^- (\S+) \(new", told, re.M)


def lines(rec: dict, before: list[str], words: dict) -> list[tuple[str, str]]:
    """[(who, what)], as the record has it."""
    from ccx import agents
    move, check, wrote = rec["quota_fallback"], rec["check"], rec["result"]["files_changed"]
    first, second = (agents.get(move[k]).display() for k in ("from", "to"))
    return [(first, words["wrote"].format(files=", ".join(before))),
            (first, words["stop"].format(why=rec["quota_stop"]["text"].split(" {")[0])),
            ("ccx", words["over"].format(to=second)),
            (second, words["wrote"].format(files=", ".join(sorted(wrote)))),
            ("ccx", words["check"].format(cmd=CHECK, result=words["passed" if check["passed"] else "failed"]))]


def show(who: str, what: str) -> None:
    wide = sum(2 if ord(c) > 0x2E80 else 1 for c in who)
    print(f"  {who}{' ' * max(1, 13 - wide)}{what}", flush=True)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    words = WORDS[language()]
    print(f"\n{words['title']}\n({words['note']})\n", flush=True)
    show(words["you"], words["job"].format(task=TASK))
    for who, what in lines(*record(Path(sys.argv[1])), words):
        show(who, what)
    print(f"\n{words['end']}\n", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
