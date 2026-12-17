"""Per-piece behaviour for the fake CLIs, written into each piece's own brief (several pieces of one queue run in
one test, and FAKE_WRITE would write the same files for every one of them):

  WRITE[path=content]   the builder writes that file (in its working folder: the piece's worktree), making its folders
  DELETE[path]          the builder deletes that file (before any WRITE: DELETE[a] WRITE[b=...] is a rename)
  FAILPIECE             the builder gives up: status blocked, and so does every later turn of that same
                        conversation (a resume or a climb sends a follow-up without the brief)
  FAILONCE              the builder gives up at once, writing nothing; a later turn (a resume whose message carries
                        its own WRITE[...]) works as usual

  HANGONCE[key]         after any WRITE / DELETE, the first call whose prompt has it waits FAKE_HANG_ONCE_S seconds
                        (default 60) before it answers, so it can be stopped or cut off there; later calls with the same
                        key (a file next to FAKE_LOG remembers it) do not wait. A review prompt waits too
  FAKE_MARKS_WHEN_CONTINUED (env)  marks added to a prompt that says "(continued)", the words `ccx resume w-...`
                        sends a stage cut off in its run instead of its note

A review prompt (it quotes the brief) writes nothing and never fails."""
import os
import re
import time


def _hang_once(prompt: str) -> None:
    log = os.environ.get("FAKE_LOG")
    for key in re.findall(r"HANGONCE\[([A-Za-z0-9_-]+)\]", prompt):
        seen = os.path.join(os.path.dirname(log) if log else ".", f"fake-hang-{key}")
        if not os.path.exists(seen):
            open(seen, "w").close()
            time.sleep(float(os.environ.get("FAKE_HANG_ONCE_S") or 60))


def apply(prompt: str, session: str) -> bool:
    """Write the files the prompt asks for; True when this piece is to fail."""
    if "(continued)" in prompt:      # `ccx resume w-...` sends its own words, not the note: marks for that call
        prompt += " " + os.environ.get("FAKE_MARKS_WHEN_CONTINUED", "")
    if "[ccx review" in prompt:
        _hang_once(prompt)
        return False
    if "FAILONCE" in prompt:
        return True
    for path in re.findall(r"DELETE\[([^\]]+)\]", prompt):
        os.remove(path)
    for path, content in re.findall(r"WRITE\[([^=\]]+)=([^\]]*)\]", prompt):
        if os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    _hang_once(prompt)
    log = os.environ.get("FAKE_LOG")
    failed = os.path.join(os.path.dirname(log), "fake-failpieces") if log else None
    if "FAILPIECE" in prompt:
        if failed:
            with open(failed, "a", encoding="utf-8") as fh:
                fh.write(session + "\n")
        return True
    if failed and os.path.exists(failed):
        with open(failed, encoding="utf-8") as fh:
            return session in fh.read().split()
    return False
