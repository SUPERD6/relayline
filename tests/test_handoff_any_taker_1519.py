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
    assert "finish the item book review" in out and "not shown to codex at a session start yet" in out
    assert project.pending_handoff(repo, "claude") == ""               # once for claude
    assert "finish the item book review" in project.pending_handoff(repo, "codex")   # codex still gets it
    assert "codex" in _seen(repo)


def test_handoffs_codex_already_read_are_not_shown_to_others(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- read by codex\n")
    assert "read by codex" in project.pending_handoff(repo, "codex")
    assert project.pending_handoff(repo, "claude") == ""
    assert project.pending_handoff(repo, "claude") == ""


def test_own_handoffs_first_others_in_one_line(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "codex", "codex", "## Next\n- for codex itself\n")
    _handoff(repo, "antigravity", "claude", "## Next\n- for claude\n")
    out = project.pending_handoff(repo, "claude")
    assert out.startswith("[ccx handoff to you from antigravity]") and project.handoff_for_me
    assert "for claude" in out
    assert "1 handoff(s) to codex not shown to them at a session start yet" in out and "for codex itself" in out
    assert project.pending_handoff(repo, "claude") == ""


def test_many_unread_for_others_stay_bounded(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    for i in range(14):
        _handoff(repo, "claude", "codex", f"## Next\n- step {i:02d}\n")
    out = project.pending_handoff(repo, "claude")
    assert "step 13" in out and not project.handoff_for_me           # the newest one, whole; none to claude
    assert out.count("\n- ") <= project.HANDOFF_OLDER_MAX + 3         # older ones one line each, capped
    assert "earlier one(s)" in out
    assert project.pending_handoff(repo, "claude") == ""
    assert "step 13" in project.pending_handoff(repo, "codex")       # nothing taken from codex


def test_deferred_marking_covers_others_too(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- deferred\n")
    assert "deferred" in project.pending_handoff(repo, "claude", defer=True)
    assert "claude" not in _seen(repo)
    project.commit_handoff()
    assert project.pending_handoff(repo, "claude") == ""


def _put(repo, by, to, ts, body):
    stamp = ts.replace(":", "")
    f = repo / ".ccx" / "handoffs" / f"{stamp}-{by}-to-{to}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"<!-- ccx:handoff from={by} to={to} ts={ts} -->\n# Handoff {by} -> {to} ({ts})\n\n{body}",
                 encoding="utf-8")


def test_my_handoff_the_addressee_answered_is_not_shown_back_to_me(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _put(repo, "codex", "claude", "2026-12-16T10:00:00", "## Next\n- old step\n")
    _put(repo, "claude", "codex", "2026-12-16T11:00:00", "## Next\n- new step\n")
    out = project.pending_handoff(repo, "codex")
    assert "new step" in out and "old step" not in out               # claude answered codex: codex has the reply
    assert "old step" in project.pending_handoff(repo, "claude")     # claude still gets it


def test_a_later_handoff_by_the_addressee_to_someone_else_hides_nothing(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _put(repo, "claude", "codex", "2026-12-16T10:00:00", "## Next\n- never read by codex\n")
    _put(repo, "codex", "codex", "2026-12-16T11:00:00", "## Next\n- note to itself\n")
    assert "never read by codex" in project.pending_handoff(repo, "claude")


def test_own_handoffs_wait_for_a_new_conversation(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- mine\n")
    asked = []
    assert project.pending_handoff(repo, "claude", own=lambda: asked.append(1) or False) == ""   # resume / compact
    assert asked and "claude" not in _seen(repo)
    assert "mine" in project.pending_handoff(repo, "claude", own=lambda: True)
    _handoff(repo, "codex", "antigravity", "## Next\n- not mine\n")
    assert "not mine" in project.pending_handoff(repo, "claude", own=lambda: False)   # others' are not held back


def test_handoffs_to_any_are_not_counted_twice(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "codex", "any", "## Next\n- for anyone\n")
    out = project.pending_handoff(repo, "claude")
    assert "for anyone" in out and project.handoff_for_me and "not shown to" not in out


def test_an_old_format_mark_of_mine_does_not_hide_handoffs_to_others(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _put(repo, "codex", "antigravity", "2026-12-16T10:00:00", "## Next\n- to antigravity\n")
    (repo / ".ccx" / "handoff.seen.json").write_text(json.dumps({"claude": "2026-12-16T12:00:00"}), encoding="utf-8")
    assert "to antigravity" in project.pending_handoff(repo, "claude")


def test_start_hook_takeover_notice_yields_only_to_handoffs_to_me(tmp_path, monkeypatch):
    from ccx import takeover
    from ccx.cli import main
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "codex", "antigravity", "## Next\n- to antigravity\n")
    calls = []
    monkeypatch.setattr(takeover, "start_line", lambda *a, **k: calls.append(k.get("skip")) or "")
    monkeypatch.setattr(takeover, "_hook_input", lambda: {"source": "startup"})
    monkeypatch.chdir(repo)
    main(["mem", "delta", "--as", "claude"])
    assert calls == [False]                                          # only a handoff to someone else: notice shown
    _handoff(repo, "codex", "claude", "## Next\n- to claude\n")
    main(["mem", "delta", "--as", "claude"])
    assert calls == [False, True]


def test_start_hook_holds_my_own_on_resume_and_reads_stdin_once(tmp_path, monkeypatch):
    from ccx import takeover
    from ccx.cli import main
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- written by claude\n")
    _handoff(repo, "claude", "antigravity", "## Next\n- also by claude\n")   # two of mine: still one read
    reads, hooks = [], []
    source = {"source": "resume"}
    monkeypatch.setattr(takeover, "_hook_input", lambda: reads.append(1) or dict(source))
    monkeypatch.setattr(takeover, "start_line", lambda *a, **k: hooks.append(k.get("hook")) or "")
    monkeypatch.chdir(repo)
    main(["mem", "delta", "--as", "claude"])
    assert len(reads) == 1 and hooks == [{"source": "resume"}]       # read once, handed on to the notice
    assert "claude" not in _seen(repo)                                # held back, not marked
    source["source"] = "startup"
    main(["mem", "delta", "--as", "claude"])
    assert "claude" in _seen(repo) and hooks[-1] == {"source": "startup"}


def test_converting_an_old_mark_keeps_handoffs_to_others_unseen(tmp_path):
    repo = work_repo(tmp_path)
    project.init(repo)
    _put(repo, "claude", "codex", "2026-12-16T09:00:00", "## Next\n- mine to codex\n")
    _put(repo, "codex", "claude", "2026-12-16T10:00:00", "## Next\n- to claude\n")
    (repo / ".ccx" / "handoff.seen.json").write_text(json.dumps({"claude": "2026-12-16T11:00:00"}), encoding="utf-8")
    _put(repo, "codex", "claude", "2026-12-16T12:00:00", "## Next\n- newer to claude\n")
    assert "newer to claude" in project.pending_handoff(repo, "claude", own=False)
    assert "2026-12-16T090000-claude-to-codex.md" not in _seen(repo)["claude"]
    assert "2026-12-16T100000-codex-to-claude.md" in _seen(repo)["claude"]   # the old mark still covers it


def test_with_the_now_card_on_stdin_is_still_read_once_and_shared(tmp_path, monkeypatch):
    # #1380 reads the start hook's input for the card too: one read, handed to #1519's check, the notice and the card.
    from ccx import now_hook, takeover
    from ccx.cli import main
    from ccx.config import paths
    from ccx.settings import set_setting
    repo = work_repo(tmp_path)
    project.init(repo)
    _handoff(repo, "claude", "codex", "## Next\n- written by claude\n")
    set_setting(paths(), "lead.now_inject", "true")
    reads, hooks, cards = [], [], []
    monkeypatch.setattr(takeover, "_hook_input", lambda: reads.append(1) or {"source": "resume"})
    monkeypatch.setattr(takeover, "start_line", lambda *a, **k: hooks.append(k.get("hook")) or "")
    monkeypatch.setattr(now_hook, "append", lambda parts, p, agent, data, **k: cards.append(data))
    monkeypatch.chdir(repo)
    main(["mem", "delta", "--as", "claude"])
    assert len(reads) == 1 and hooks == [{"source": "resume"}] and cards == [{"source": "resume"}]
    assert "claude" not in _seen(repo)                                # resume: my own handoff held back
