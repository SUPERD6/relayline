"""Per-piece behaviour for the fake CLIs, written into each piece's own brief (several pieces of one queue run in
one test, and FAKE_WRITE would write the same files for every one of them):

  WRITE[path=content]   the builder writes that file (in its working folder: the piece's worktree), making its folders
  DELETE[path]          the builder deletes that file (before any WRITE: DELETE[a] WRITE[b=...] is a rename)
  FAILPIECE             the builder gives up: status blocked, and so does every later turn of that same
                        conversation (a resume or a climb sends a follow-up without the brief)
  FAILONCE              the builder gives up at once, writing nothing; a later turn (a resume whose message carries
                        its own WRITE[...]) works as usual

A review prompt (it quotes the brief) writes nothing and never fails."""
import os
import re


def apply(prompt: str, session: str) -> bool:
    """Write the files the prompt asks for; True when this piece is to fail."""
    if "[ccx review" in prompt:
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
