"""What the fake CLIs answer to a `ccx discuss` brief. FAKE_DISCUSS="objections,agree" = the critic's answers in
successive rounds (default agree); FAKE_DISCUSS_FAIL=judge makes that role's turn fail.
Not keeping to the format: a critic answer `unparsed` (no CRITIQUE line, no [must]) stays so after ccx's reminder,
`unparsed-once` is fixed by it; FAKE_DISCUSS_JUDGE=unparsed|unparsed-once does the same for the judge (no RECOMMEND,
untagged items)."""
import os
import re


def way(prompt: str) -> dict | None:
    """`ccx way` steps: the planner's plan (FAKE_PLAN=nosteps: one with no [step] item), the judge's pick
    (FAKE_PICK=A|B, default B)."""
    m = re.search(r"\[ccx way \S+: (plan|pick)\]", prompt)
    if not m:
        return None
    base = {"status": "done", "files_changed": [], "commands_run": [], "verification": "not-run", "next_step": ""}
    if m.group(1) == "plan" and os.environ.get("FAKE_PLAN") == "nosteps":
        return {**base, "summary": "nothing to plan", "open_questions": ["[accept] it works"]}
    if m.group(1) == "plan":
        return {**base, "summary": "add a helper, then call it", "open_questions": [
            "[step] add helper in util.py", "[step] call it from main.py", "[accept] main.py uses the helper"]}
    return {**base, "summary": f"PICK: {os.environ.get('FAKE_PICK', 'B')} — smaller change",
            "open_questions": ["[reason] fewer lines"]}


def review(prompt: str, agent: str, log: str | None) -> dict | None:
    """A review brief, answered by a fake other than claude's only when FAKE_REVIEW_BY names it (#917: a pipeline with
    no Claude). FAKE_REVIEW as fake_claude reads it ("issues,pass" = the answers of successive reviews), counted in the
    same file."""
    if "[ccx review" not in prompt or agent not in (os.environ.get("FAKE_REVIEW_BY") or "").split(","):
        return None
    seq = (os.environ.get("FAKE_REVIEW") or "pass").split(",")
    cf = os.path.join(os.path.dirname(log or "."), "fake-review-count")
    n = int(open(cf).read()) if os.path.exists(cf) else 0
    open(cf, "w").write(str(n + 1))
    v = seq[min(n, len(seq) - 1)]
    seen = os.environ.get("FAKE_NOT_OPENED", "NOT OPENED: none") if "NOT OPENED: none" in prompt else ""
    return {"status": "done", "summary": f"REVIEW: {v}" + (f"\n{seen}" if seen else ""), "files_changed": [], "commands_run": [],
            "verification": "not-run", "next_step": "",
            "open_questions": ["[must] a.py:3 — off by one in the loop"] if v == "issues" else []}


def answer(prompt: str, agent: str, log: str | None) -> dict | None:
    w = way(prompt) or review(prompt, agent, log)
    if w:
        return w
    m = re.search(r"\[ccx discuss \S+ role=(\w+) round=(\d+)", prompt)
    if not m:
        return None
    role, rnd = m.group(1), int(m.group(2))
    again = "format-again]" in prompt
    if os.environ.get("FAKE_DISCUSS_FAIL") == role:
        return {"status": "blocked", "summary": "could not", "files_changed": [], "commands_run": [], "verification": "not-run", "open_questions": [], "next_step": ""}
    base = {"status": "done", "files_changed": [], "commands_run": [], "verification": "not-run", "next_step": ""}
    if role == "proposer":
        return {**base, "summary": f"{agent} proposal r{rnd}: keep one queue file",
                "open_questions": [f"[point] one file keeps writes atomic (r{rnd})", "[point] cheaper to read"]}
    if role == "critic":
        seq = (os.environ.get("FAKE_DISCUSS") or "agree").split(",")
        v = seq[min(rnd - 1, len(seq) - 1)]
        if v == "unparsed" or (v == "unparsed-once" and not again):
            return {**base, "summary": f"I think the proposal is mostly fine. r{rnd}",
                    "open_questions": ["maybe name the lock file"]}
        v = "agree" if v == "unparsed-once" else v
        return {**base, "summary": f"CRITIQUE: {v}. r{rnd}",
                "open_questions": ["[must] two writers can lose an update"] if v == "objections"
                else ["[note] name the lock file"]}
    j = os.environ.get("FAKE_DISCUSS_JUDGE", "")
    if j == "unparsed" or (j == "unparsed-once" and not again):
        return {**base, "summary": "Use one queue file with a lock.",
                "open_questions": ["one file is simpler", "the lock answers the objection"]}
    return {**base, "summary": "RECOMMEND: one queue file with a lock",
            "open_questions": ["[consensus] one file is simpler", "[disagreement] lock vs append-only log",
                               "[reason] the lock answers the lost-update objection"]}
