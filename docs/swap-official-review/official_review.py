"""Codex's own `codex exec review` behind ccx's module door (docs/swap-official-review.md): an ACP (v1) server on stdio that
does one thing, review what is not committed in the folder it is started in. Standard library only; nothing of ccx is imported.

    official_review.py acp --only-looks [--offer MODEL]...

The verdict comes from the record Codex keeps of the review (sessions/**/rollout-*-<thread>.jsonl), not from its words: the text
it prints is the same whether it found the change correct or never looked. No record, no verdict: then ccx asks its next reviewer."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path

LEVELS = ["low", "medium", "high", "xhigh"]
NOTES = (2, 3)                       # Codex's P2 and P3 are notes for the person; P0 and P1 hold the change up
CHANGE = re.compile(r"(?ms)^## The change \(git diff .*?^<<<ccx-ref (\w+)\n(.*?)\nccx-ref \1>>>$")      # its part of ccx's brief
HEADS = ("diff --git ", "index ", "+++ b/")
IDS = "Return these two fields unchanged in the final JSON result: "
ALIVE_S = 20                         # a review is silent for minutes; ccx takes a silent program for a dead one


class NoVerdict(Exception):
    pass


def put(message):
    with WRITING:
        sys.stdout.buffer.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()


def update(session, kind, text, **more):
    put({"method": "session/update", "params": {"sessionId": session, "update": {
        "sessionUpdate": kind, "content": {"type": "text", "text": text}, **more}}})


def options(chosen, offered):
    def select(key, values):
        return {"id": key, "name": key, "category": key, "type": "select", "currentValue": chosen[key],
                "options": [{"value": v, "name": v} for v in values]}
    return [*([select("model", offered)] if offered else []), select("thought_level", LEVELS)]


def which(name):
    """shutil.which, but never from the current directory: that is the folder under review, and Windows looks there first."""
    if os.name != "nt":
        return shutil.which(name)
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip().strip('"')
        for end in (".exe", ".cmd", ".bat"):
            if os.path.splitdrive(folder)[0] and os.path.isabs(folder) and os.path.isfile(at := os.path.join(folder, name + end)):
                return at
    return None


def git(*args):
    program = which("git")
    if not program:
        raise NoVerdict("git is not on PATH")
    r = subprocess.run([program, "-c", "core.quotepath=off", "-c", "core.fsmonitor=false", *args],
                       stdin=subprocess.DEVNULL, capture_output=True)
    if r.returncode:
        raise NoVerdict(f"git {args[0]}: {r.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return r.stdout.decode("utf-8", "replace")


def all_uncommitted(brief):
    """Codex is asked for what is not committed; ccx's change begins where the work began. If part of it was committed since,
    Codex would call the rest correct, or nothing at all: then there is no verdict."""
    heads = [x for m in CHANGE.finditer(brief) for x in m[2].split("\n") if x.startswith(HEADS)]
    if not heads:
        raise NoVerdict("the brief shows no change to compare with what is not committed here")
    known = set(git("diff", "--no-ext-diff", "--no-textconv", "--no-relative", "--submodule=short", "--src-prefix=a/", "--dst-prefix=b/",
                    "HEAD").split("\n"))
    known |= {"+++ b/" + n for n in git("ls-files", "--others", "--exclude-standard", "--full-name", "-z", ":/").split("\0")}
    if any(x not in known for x in heads):
        raise NoVerdict("codex exec review --uncommitted would not see this change whole: part of it is committed already, its files "
                        "were edited before the work began, or the brief was cut in the middle of a file's name")


def record(thread):
    """The review as Codex wrote it down, or None."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    for f in (home / "sessions").rglob(f"rollout-*{thread}.jsonl"):
        for line in f.read_text(encoding="utf-8", errors="replace").split("\n"):
            try:
                item = json.loads(line)["payload"]["item"]
                if item["type"] == "ExitedReviewMode" and isinstance(item["review_output"], dict):
                    return item["review_output"]
            except (ValueError, KeyError, TypeError):
                continue
    return None


def codex():
    at = os.environ.get("OFFICIAL_CODEX") or which("codex")
    if not at:
        raise NoVerdict("codex is not on PATH")
    return [*([sys.executable] if at.endswith(".py") else []), at]


def official(chosen):
    """(the review as Codex wrote it down, what it used)"""
    argv = [*codex(), "exec", "--sandbox", "read-only", "review",
            "--uncommitted", "--json", "--effort", chosen["thought_level"]]
    if chosen["model"]:
        argv += ["--model", chosen["model"]]
    r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True)
    thread, used, error = "", {}, ""
    for line in r.stdout.decode("utf-8", "replace").split("\n"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        thread = e.get("thread_id") or thread
        used = e.get("usage") or used
        if e.get("type") in ("error", "turn.failed"):
            error = str(e.get("message") or (e.get("error") or {}).get("message") or error)
    if r.returncode:
        raise NoVerdict(error or r.stderr.decode("utf-8", "replace").strip()[-600:] or f"codex exec review: exit code {r.returncode}")
    found = record(thread) if thread else None
    if not found or found.get("overall_correctness") not in ("patch is correct", "patch is incorrect"):
        raise NoVerdict("codex exec review ended, but its record holds no verdict")
    return found, used


def answer(found):
    """Its findings in the words ccx's reviewers use."""
    items = []                       # "Codex:" first: ccx takes a [must] that begins with a word like "hardening" for a note
    for f in found.get("findings") or []:
        at = f.get("code_location") or {}
        where = f"{at.get('absolute_file_path', '?')}:{(at.get('line_range') or {}).get('start', '?')}"
        try:
            where = Path(where).relative_to(Path.cwd()).as_posix()
        except ValueError:
            pass
        tag = "note" if f.get("priority") in NOTES else "must"           # one without a priority is not made light of
        items.append(f"[{tag}] Codex: {where} — {f.get('title')}: {f.get('body')}")
    why = str(found.get("overall_explanation") or "").strip()
    if found["overall_correctness"] == "patch is incorrect" and not any(x.startswith("[must]") for x in items):
        items.insert(0, f"[must] Codex: {why or 'the change is incorrect (it names no line)'}")
    items.sort(key=lambda x: not x.startswith("[must]"))
    verdict = "issues" if items and items[0].startswith("[must]") else "pass"
    return {"status": "done", "summary": f"REVIEW: {verdict}. {why}".strip(), "files_changed": [], "commands_run": [],
            "verification": "codex exec review --uncommitted", "open_questions": items, "next_step": ""}


def prompt(session, text, chosen):
    if "[ccx review" not in text:
        return {"status": "blocked", "summary": "This module only reviews; give the task itself to another AI.",
                "files_changed": [], "commands_run": [], "verification": "not-run", "open_questions": [], "next_step": ""}, {}
    all_uncommitted(text)
    over = threading.Event()

    def alive():
        while not over.wait(ALIVE_S):
            update(session, "agent_thought_chunk", "codex is reviewing")
    threading.Thread(target=alive, daemon=True).start()
    try:
        found, used = official(chosen)
    finally:
        over.set()
    return answer(found), used


def serve(offered):
    chosen, session = {"model": offered[0] if offered else "", "thought_level": "high"}, None
    for line in sys.stdin.buffer:
        m = json.loads(line)
        method, params, rid = m.get("method"), m.get("params") or {}, m.get("id")
        if method == "initialize":
            put({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": [],
                                       "agentInfo": {"name": "official-review", "version": "0.1.0"}}})
        elif method == "session/new":
            session = str(uuid.uuid4())
            put({"id": rid, "result": {"sessionId": session, "configOptions": options(chosen, offered)}})
        elif method == "session/set_config_option":
            chosen[params["configId"]] = params["value"]
            put({"id": rid, "result": {"configOptions": options(chosen, offered)}})
        elif method == "session/prompt":
            text = "\n".join(p.get("text", "") for p in params["prompt"])
            try:
                said, used = prompt(session, text, chosen)
            except NoVerdict as e:
                put({"id": rid, "error": {"code": -32603, "message": str(e)}})
                continue
            if IDS in text:
                said |= json.loads(text.rsplit(IDS, 1)[1].splitlines()[0])
            update(session, "agent_message_chunk", json.dumps(said, ensure_ascii=False), messageId="1")
            usage = {"inputTokens": used.get("input_tokens", 0), "cachedReadTokens": used.get("cached_input_tokens", 0),
                     "outputTokens": used.get("output_tokens", 0), "thoughtTokens": used.get("reasoning_output_tokens", 0),
                     "totalTokens": used.get("input_tokens", 0) + used.get("output_tokens", 0)}
            put({"id": rid, "result": {"stopReason": "end_turn", **({"usage": usage} if used else {})}})
        elif rid is not None:
            put({"id": rid, "error": {"code": -32601, "message": f"not offered: {method}"}})


WRITING = threading.Lock()
if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--version"]:
        try:                             # ccx doctor compares it with the version in plugin.json: Codex's is the one that counts
            subprocess.run([*codex(), "--version"], stdin=subprocess.DEVNULL)
        except NoVerdict as e:
            sys.exit(str(e))
    elif args[:1] != ["acp"] or "--only-looks" not in args:
        sys.exit("usage: official_review.py acp --only-looks [--offer MODEL]...")
    else:
        serve([b for a, b in zip(args, args[1:]) if a == "--offer"])
