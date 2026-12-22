"""#1519: a handoff written to one agent is seen by whoever takes the work over, not only by the agent named."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import work_repo  # noqa: E402

from ccx import project  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def _handoff(repo, by, to, text):
    r = subprocess.run([sys.executable, "-B", "-X", "utf8", str(REPO / "ccx.py"), "handoff", "--cwd", str(repo),
                        "--by", by, "--to", to, text], cwd=str(repo), capture_output=True, text=True,
                       encoding="utf-8", env=dict(os.environ))
    assert r.returncode == 0, r.stderr


def _seen(repo):
    f = repo / ".ccx" / "handoff.seen.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def test_handoff_to_codex_is_shown_to_claude_once_and_still_waits_for_codex(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- finish the item book review\n")
    out = project.pending_handoff(repo, "claude")
    assert "finish the item book review" in out and "not read by codex yet" in out
    assert project.pending_handoff(repo, "claude") == ""               # once for claude
    assert "finish the item book review" in project.pending_handoff(repo, "codex")   # codex still gets it
    assert "codex" in _seen(repo)


def test_handoffs_codex_already_read_are_not_shown_to_others(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- read by codex\n")
    assert "read by codex" in project.pending_handoff(repo, "codex")
    assert project.pending_handoff(repo, "claude") == ""
    assert project.pending_handoff(repo, "gemini") == ""


def test_own_handoffs_first_others_in_one_line(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "codex", "codex", "## Next\n- for codex itself\n")
    _handoff(repo, "gemini", "claude", "## Next\n- for claude\n")
    out = project.pending_handoff(repo, "claude")
    assert out.startswith("[ccx handoff to you from gemini]")
    assert "for claude" in out
    assert "1 handoff(s) to codex not read by them yet" in out and "for codex itself" in out
    assert project.pending_handoff(repo, "claude") == ""


def test_many_unread_for_others_stay_bounded(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    for i in range(14):
        _handoff(repo, "claude", "codex", f"## Next\n- step {i:02d}\n")
    out = project.pending_handoff(repo, "gemini")
    assert "step 13" in out                                          # the newest one, whole
    assert out.count("\n- ") <= project.HANDOFF_OLDER_MAX + 3         # older ones one line each, capped
    assert "earlier one(s)" in out
    assert project.pending_handoff(repo, "gemini") == ""
    assert "step 13" in project.pending_handoff(repo, "codex")       # nothing taken from codex


def test_deferred_marking_covers_others_too(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- deferred\n")
    assert "deferred" in project.pending_handoff(repo, "gemini", defer=True)
    assert "gemini" not in _seen(repo)
    project.commit_handoff()
    assert project.pending_handoff(repo, "gemini") == ""


def _put(repo, by, to, ts, body):
    stamp = ts.replace(":", "")
    f = repo / ".ccx" / "handoffs" / f"{stamp}-{by}-to-{to}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"<!-- ccx:handoff from={by} to={to} ts={ts} -->\n# Handoff {by} -> {to} ({ts})\n\n{body}",
                 encoding="utf-8")


def test_a_handoff_the_addressee_answered_later_is_not_shown_to_others(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _put(repo, "codex", "claude", "2026-12-16T10:00:00", "## Next\n- old step\n")
    _put(repo, "claude", "codex", "2026-12-16T11:00:00", "## Next\n- new step\n")
    out = project.pending_handoff(repo, "antigravity")
    assert "new step" in out and "old step" not in out
